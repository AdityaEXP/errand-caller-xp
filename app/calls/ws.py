import json
import asyncio
import time
import statistics

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app import db
from app.calls.state import CallState, add_user, set_model_heard, turn
from app.llm import client, extract_result
from app.prompts import SYSTEM_PROMPT

router = APIRouter()

# Store active chat sessions
# We will now store Gemini's chat session objects
sessions = {}


async def respond(websocket, state, t0):
    first_token_ms = None
    should_end = False
    spoken = []
    buffer = ""                                   # NEW: holds text that might be part of [END]

    MARKER = "[END]"
    async def send(text):                         # NEW: one place that speaks text
        spoken.append(text)
        await websocket.send_text(json.dumps(
            {"type": "text", "token": text, "last": False}))

    async def filler_timer():
        await asyncio.sleep(2)
        if first_token_ms is None:
            await send("One moment, please. ")    # via send() so it is saved in the history too
            print("Filler sent (model slow)")

    filler_task = asyncio.create_task(filler_timer())

    try:
        stream = await client.chat.completions.create(
            model=state.model,
            messages=[{"role": "system", "content": state.system_prompt}] + state.history,
            stream=True,
        )

        async for chunk in stream:
            if not chunk.choices:                 # NEW: some chunks carry no text
                continue
            delta = chunk.choices[0].delta.content
            if not delta:
                continue
            if first_token_ms is None:
                first_token_ms = (time.perf_counter() - t0) * 1000
                state.latencies.append(first_token_ms)
                filler_task.cancel()

            # NEW: find [END] even when it arrives split across chunks
            buffer += delta
            if MARKER in buffer:
                should_end = True
                buffer = buffer.replace(MARKER, "")

            cut = buffer.rfind("[")
            if cut != -1 and MARKER.startswith(buffer[cut:]):
                to_send, buffer = buffer[:cut], buffer[cut:]   # wait: could be "[EN..."
            else:
                to_send, buffer = buffer, ""

            if to_send:
                await send(to_send)

        # NEW: flush leftovers, but drop a half-finished marker like "[EN"
        if buffer and not MARKER.startswith(buffer):
            await send(buffer)

        await websocket.send_text(json.dumps({"type": "text", "token": "", "last": True}))

        reply = "".join(spoken).strip()
        state.history.append(turn("assistant", reply))    # saved only if the reply finished
        print(f"Agent: {reply}")
        total_ms = (time.perf_counter() - t0) * 1000
        print(f"Latency: first token {first_token_ms or 0:.0f} ms | full reply {total_ms:.0f} ms")

        if should_end and reply.endswith("?"):   # NEW: never hang up on a question
            print("Ignored [END] on a question")
            should_end = False

        if should_end:
            await asyncio.sleep(3)
            await websocket.send_text(json.dumps({"type": "end"}))
            print("Sent end: agent hung up")

    except asyncio.CancelledError:
        print("Reply cancelled")
        raise
    except Exception as e:
        print(f"Error during response generation: {e}")
        try:
            await websocket.send_text(json.dumps({
                "type": "text",
                "token": "Sorry, I had a small glitch. Could you say that again?",
                "last": True}))
        except Exception:
            pass
    finally:
        filler_task.cancel()

async def finish_call(state):
    if state.latencies:
        print(f"Call summary: {len(state.latencies)} turns | "
              f"median first token {statistics.median(state.latencies):.0f} ms | "
              f"worst {max(state.latencies):.0f} ms")

    if not state.history:
        state.task.status = "no_conversation"
        print(f"Task {state.task.id}: no conversation")
        return

    lines = []
    for i, m in enumerate(state.history):
        who = "Agent" if m["role"] == "assistant" else "Business"
        cut = " [cut off]" if i in state.cut_off else ""
        lines.append(f"{who}: {m['content']}{cut}")
    transcript = "\n".join(lines)

    record = {"task_id": state.task.id, "call_sid": state.call_sid, "transcript": transcript}
    try:
        result = await extract_result(state.task, transcript)
        state.task.status = "done" if result.outcome == "completed" else result.outcome
        state.task.result = result.answer
        record.update(result.model_dump())
        print(f"Task {state.task.id} → {state.task.status}: {state.task.result}")

        await db.update_task(state.task.id, {
            "status": result.outcome,
            "result": result.model_dump(),
            "last_call_sid": state.call_sid,
        })
        
    except Exception as e:
        record["extraction_error"] = str(e)   # the transcript is still saved
        print(f"Extraction failed for task {state.task.id}: {e}")

    # with open("results.jsonl", "a", encoding="utf-8") as f:
    #     f.write(json.dumps(record) + "\n")

    try:
        await db.save_call(state.call_sid, record)
        print(f"Saved call {state.call_sid}")
    except Exception as e:
        print(f"Call save failed ({e})")


async def start_call(message) -> CallState | None:
    """Build call state from Twilio's setup message, or return None if there's no valid task."""
    params = message.get("customParameters") or {}
    raw_id = str(params.get("task_id", ""))
    task = await db.get_task(int(raw_id)) if raw_id.isdigit() else None

    if task is None:
        print(f"Setup without a valid task_id ({raw_id!r}). Ending call.")
        return None

    state = CallState(
        call_sid=message["callSid"],
        task=task,
        system_prompt=SYSTEM_PROMPT.format(
            business_name=task.business,
            customer_name=task.customer,
            goal=task.goal,
            facts=task.facts,
        ),
    )
    sessions[state.call_sid] = state
    await db.update_task(task.id, {"status": "calling"})
    print(f"Outbound call {state.call_sid} for task {task.id}: {task.business}")
    return state

@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    """One WebSocket = one call. Routes Twilio's messages to the right handler."""
    await websocket.accept()
    state: CallState | None = None
    reply_task: asyncio.Task | None = None

    def cancel_reply():
        if reply_task and not reply_task.done():
            reply_task.cancel()

    try:
        while True:
            message = json.loads(await websocket.receive_text())
            kind = message["type"]

            if kind == "setup":
                state = await start_call(message)
                if state is None:
                    await websocket.send_text(json.dumps({"type": "end"}))
                    break

            elif kind == "prompt" and state:
                t0 = time.perf_counter()
                print(f"Business: {message['voicePrompt']}")
                cancel_reply()                                   # a new prompt replaces any old reply
                add_user(state, message["voicePrompt"])
                reply_task = asyncio.create_task(respond(websocket, state, t0))

            elif kind == "interrupt" and state:
                cancel_reply()
                heard = message.get("utteranceUntilInterrupt", "")
                set_model_heard(state, heard)
                print(f"Interrupted. Business heard: {heard!r}")
            elif kind == "error":
                print(f"Twilio error: {message.get('description')}")
            else:
                print(f"Unhandled message: {kind}")

    except WebSocketDisconnect:
        print(f"Call ended: {state.call_sid if state else 'before setup'}")
    finally:
        cancel_reply()
        if state:
            sessions.pop(state.call_sid, None)
            await finish_call(state)
