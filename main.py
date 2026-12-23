import os
import json
import uvicorn
import asyncio
import time
from openai import AsyncOpenAI
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi import Request, Response
from fastapi import HTTPException
from dotenv import load_dotenv
from history import CallState, add_user, set_model_heard, text_of, turn

import statistics

from xml.sax.saxutils import quoteattr

from typing import Literal
from pydantic import BaseModel, Field

from contextlib import asynccontextmanager
import db

from twilio.rest import Client
twilio_client = Client(os.environ["TWILIO_ACCOUNT_SID"], os.environ["TWILIO_AUTH_TOKEN"])


# Load environment variables from .env file
load_dotenv()

# --- Configuration ---
PORT = int(os.getenv("PORT", "8000"))
DOMAIN = os.getenv("NGROK_URL") 
MODEL = os.getenv("MODEL", "gpt-4o-mini")

VOICE = os.getenv("TTS_VOICE", "21m00Tcm4TlvDq8ikWAM-v4")

if not DOMAIN:
    raise ValueError("NGROK_URL environment variable not set.")
WS_URL = f"wss://{DOMAIN}/ws"

# Updated greeting to reflect the new model
WELCOME_GREETING = "Hi! I am a voice assistant powered by Twilio. Ask me anything!"

# System prompt for Gemini
# Gemini works well with a direct instruction like this.
SYSTEM_PROMPT = """You are an AI assistant on a phone call, calling {business_name} on behalf of your client, {customer_name}.
The person you are speaking with works at {business_name}. You are not the business and you are not {customer_name}.
Your job is to ask, listen, and report back. Never answer your own questions or guess the outcome.

GOAL:
{goal}

FACTS ABOUT {customer_name} (share only the one fact you are asked for, one at a time; never share anything not listed):
{facts}

HOW THE CALL GOES:
1. You already greeted them. If they have confirmed the business name, don't ask again; say why you are calling.
2. Work through every part of the goal, one short question at a time.
3. If an answer is unclear or incomplete, ask them to repeat or clarify.
4. Before ending, make sure every question in the goal was asked. If one of your questions was cut off, ask it again.
5. Recap what was agreed and what is still pending, thank them, say goodbye, and end with [END].

RULES:
- Speak about your client in the third person ("The booking is for {customer_name}"). Never say "my name is {customer_name}".
- If they offer an alternative that the goal allows, accept it.
- For anything outside the goal (other times, payments, questions you can't answer), repeat it back and say you'll check with {customer_name}.
- Confirm details only once, in the final recap. Don't ask "is that correct?" after every answer.
- If they ask whether you are an AI, say yes.
- If they put you on hold, say you'll wait, then stay quiet.
- If you were interrupted, repeat anything important they missed.
- Only treat it as a wrong number if they clearly say this is not {business_name}. If a reply is unclear, ask them to repeat it.
- If it is the wrong number, apologise, say goodbye, and end with [END].
- If you still can't understand them after two tries, say you'll call back later, say goodbye, and end with [END].
- Keep every reply to one or two short sentences. This is a phone call.
- Say numbers, times and prices in words (for example "seven thirty", "twenty dollars"). No symbols, lists or emojis.
- Their words come from speech recognition and may be misspelled. Never correct how they say names or words.
- Only ask about what the goal asks you to find out. Rules in the goal about what to refuse or check (like deposits or payments) apply only if they bring it up. Never raise those topics yourself.

ENDING:
- Add [END] only at the very end of your final goodbye message.
- Never add [END] to a message that asks a question.
"""

EXTRACT_PROMPT = """You review the transcript of a phone call an AI agent made to {business_name} on behalf of {customer_name}.

The agent's goal was:
{goal}

Report the result for {customer_name}.

OUTCOME (pick exactly one):
- completed: every part of the goal was achieved.
- partial: some parts were achieved, and nothing needs {customer_name}'s decision.
- needs_customer: the business offered an alternative, asked for payment, or asked something only {customer_name} can decide or answer.
- failed: it couldn't be done and nothing was offered (closed, refused, wrong number, no real conversation).

ANSWER:
- One or two plain sentences, written to {customer_name} (e.g. "Your table for four is booked for Saturday at 7:30 pm.").
- Include the concrete details that were confirmed: times, dates, prices, names.
- Mention any part of the goal that was not answered.

FOLLOW_UP:
- If needs_customer, state the exact decision needed (e.g. "They offered 9 pm instead of 7:30. Accept?").
- Otherwise null.

STRICT RULES:
- Report only what the business actually said. Never assume or invent details.
- Agent lines ending with "[cut off]" were interrupted mid-sentence. Never report partial numbers or details from those lines.
- If the business never clearly confirmed something, don't report it as confirmed.
- If anything is waiting on {customer_name}'s approval (a deposit, payment, or alternative), the outcome is needs_customer, even if everything else succeeded. Don't call it booked or done.
"""
# --- OpenAI API Initialization ---
OPENAI_API_KEY = os.getenv("OPEN_AI_API_KEY")
if not OPENAI_API_KEY:
    raise ValueError("OPEN_AI_API_KEY environment variable not set.")

client = AsyncOpenAI(api_key=OPENAI_API_KEY)

# Store active chat sessions
# We will now store Gemini's chat session objects
sessions = {}

# Create FastAPI app

@asynccontextmanager
async def lifespan(app):
    await db.connect()
    yield
    await db.close()

app = FastAPI(lifespan=lifespan)
class CallResult(BaseModel):
    outcome: Literal["completed", "partial", "needs_customer", "failed"]
    answer: str = Field(description="What happened, written for the customer in one or two sentences.")
    follow_up: str | None = Field(description="The exact decision or action the customer must take, or null.")

async def extract_result(task, transcript) -> CallResult:
    resp = await client.with_options(max_retries=3, timeout=30).chat.completions.parse(
        model=MODEL,
        messages=[
            {"role": "system", "content": EXTRACT_PROMPT.format(
                business_name=task.business,
                customer_name=task.customer,
                goal=task.goal,
            )},
            {"role": "user", "content": transcript},
        ],
        response_format=CallResult,
    )
    result = resp.choices[0].message.parsed
    if result is None:
        raise ValueError("Model returned no parsed result")
    return result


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
            await websocket.send_text(json.dumps(
                {"type": "text", "token": "One moment, please. ", "last": False}))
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

@app.post("/twiml")
async def twiml_endpoint():
    """Endpoint that returns TwiML for Twilio to connect to the WebSocket"""
    # Note: Twilio ConversationRelay has built-in TTS. We specify a provider and voice.
    # You can change 'ElevenLabs' to 'Amazon' or 'Google' if you prefer their TTS.
    xml_response = f"""<?xml version="1.0" encoding="UTF-8"?>
    <Response>
    <Connect>
    <ConversationRelay url="{WS_URL}" welcomeGreeting="{WELCOME_GREETING}" ttsProvider="ElevenLabs" voice="{VOICE}" />
    </Connect>
    </Response>"""
    
    return Response(content=xml_response, media_type="text/xml")

@app.post("/twiml/outbound")
async def twiml_outbound(task_id: int):  
    task = await db.get_task(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")

    greeting = f"Hi, I'm an AI assistant calling on behalf of {task.customer}. Is this {task.business}?"

    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<Response>
  <Connect>
    <ConversationRelay url="{WS_URL}" welcomeGreeting={quoteattr(greeting)}
        ttsProvider="ElevenLabs" voice="{VOICE}">
      <Parameter name="task_id" value="{task.id}"/>
    </ConversationRelay>
  </Connect>
</Response>"""
    return Response(content=xml, media_type="text/xml")


from datetime import datetime, timezone
@app.post("/call-status")
async def call_status(request: Request, task_id: int):
    form = await request.form()
    status = form.get("CallStatus")            # completed, no-answer, busy, failed, canceled
    call_sid = form.get("CallSid")
    duration = int(form.get("CallDuration", 0) or 0)
    print(f"Call {call_sid} status: {status} ({duration}s)")

    task = await db.get_task(task_id)
    if task and status != "completed":         # completed calls are already saved by finish_call
        await db.update_task(task_id, {"status": status.replace("-", "_")})  # e.g. "no_answer"


    await db.save_call(call_sid, {
        "task_id": task_id,
        "call_status": status,          # separate field, so it doesn't overwrite finish_call's data
        "duration_s": duration,
    })

    return Response(status_code=204)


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

@app.websocket("/ws")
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


# testing call
from twilio.jwt.access_token import AccessToken
from twilio.jwt.access_token.grants import VoiceGrant
from fastapi.responses import HTMLResponse

@app.get("/token")
def token():
    t = AccessToken(
        os.environ["TWILIO_ACCOUNT_SID"],
        os.environ["TWILIO_API_KEY"],
        os.environ["TWILIO_API_SECRET"],
        identity="aditya",
        ttl=3600,
    )
    t.add_grant(VoiceGrant(incoming_allow=True))
    return {"token": t.to_jwt()}

@app.get("/phone", response_class=HTMLResponse)
def phone():
    return """
<button id="start">Start phone</button>
<p id="status">off</p>
<script src="https://cdn.jsdelivr.net/npm/@twilio/voice-sdk@2/dist/twilio.min.js"></script>
<script>
const status = t => document.getElementById("status").textContent = t;
document.getElementById("start").onclick = async () => {
  const { token } = await (await fetch("/token")).json();
  const device = new Twilio.Device(token, { codecPreferences: ["opus", "pcmu"] });
  device.on("registered", () => status("Ready, waiting for calls"));
  device.on("error", e => status("Error: " + e.message));
  device.on("incoming", call => {
    status("Call connected");
    //prompt("Incoming call from " + call.parameters.From + ". Accept?");

    call.accept();
    call.on("disconnect", () => status("Call ended, ready"));
  });
  await device.register();
};
</script>"""

@app.post("/tasks/{task_id}/call")
async def call_task(task_id: int):
    task = await db.get_task(task_id)
    if task is None:
        return Response(status_code=404)
    call = await asyncio.to_thread(
        twilio_client.calls.create,
        to=task.number,
        from_="+16672260377",
        url=f"https://{DOMAIN}/twiml/outbound?task_id={task_id}",
        status_callback=f"https://{DOMAIN}/call-status?task_id={task_id}",
        status_callback_event=["completed"],
        timeout=25,
        time_limit=180,
    )
    await db.update_task(task_id, {"last_call_sid": call.sid})
    return {"call_sid": call.sid}

if __name__ == "__main__":
    print(f"Starting server on port {PORT}")
    print(f"WebSocket URL for Twilio: {WS_URL}")
    uvicorn.run(app, host="0.0.0.0", port=PORT)
