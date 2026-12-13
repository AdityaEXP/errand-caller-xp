import os
import json
import uvicorn
import asyncio
import time
from google import genai
from google.genai import types
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import Response
from fastapi import HTTPException
from dotenv import load_dotenv
from tools import get_store_hours

import statistics

from xml.sax.saxutils import quoteattr
from tasks import TASKS

from typing import Literal
from pydantic import BaseModel

# Load environment variables from .env file
load_dotenv()

# --- Configuration ---
PORT = int(os.getenv("PORT", "8000"))
DOMAIN = os.getenv("NGROK_URL") 

VOICE = os.getenv("TTS_VOICE", "21m00Tcm4TlvDq8ikWAM-v4")

if not DOMAIN:
    raise ValueError("NGROK_URL environment variable not set.")
WS_URL = f"wss://{DOMAIN}/ws"

# Updated greeting to reflect the new model
WELCOME_GREETING = "Hi! I am a voice assistant powered by Twilio and Google Gemini. Ask me anything!"

# System prompt for Gemini
# Gemini works well with a direct instruction like this.
SYSTEM_PROMPT = """You are an AI assistant making a phone call on behalf of a customer named {customer_name}.
You are calling {business_name}. The person you are speaking with works at {business_name}.
You are NOT the business. You do NOT know the answer to your question. Your job is to ASK and LISTEN.

Your goal: {goal}

Information you may share only if they ask, to verify the customer: {facts}
Never share anything that is not listed here.

How to run the call:
1. You already greeted them and asked if this is {business_name}. When they confirm, briefly say why you are calling.
2. Ask your question in one or two short sentences.
3. Listen. If the answer is unclear or incomplete, ask one short follow-up. For example, if something is not ready, ask when it will be.
4. When you have a clear answer, repeat it back to confirm, thank them, and say goodbye.

Rules:
- Never answer your own question or guess the outcome. Only report what they actually say.
- If they ask something you do not know, say you will check with {customer_name} and call back.
- If they put you on hold, say you will wait, then stay quiet.
- If they ask whether you are an AI, say yes.
- If it is the wrong number, apologise and say goodbye.
- Keep every reply to one or two short sentences. This is a phone call.
- Say numbers and times in words. No symbols, lists or emojis."""

# --- Gemini API Initialization ---
# Get your Google API key from https://aistudio.google.com/app/apikey
GOOGLE_API_KEY = os.getenv("GOOGLE_API_KEY")
if not GOOGLE_API_KEY:
    raise ValueError("GOOGLE_API_KEY environment variable not set.")

# Initialize the Gemini client with the new SDK
client = genai.Client(api_key=GOOGLE_API_KEY)

# Store active chat sessions
# We will now store Gemini's chat session objects
sessions = {}

# Create FastAPI app
app = FastAPI()

class CallResult(BaseModel):
    outcome: Literal["completed", "partial", "needs_customer", "failed"]
    answer: str               # "Refill is ready, pickup after 5 pm"
    follow_up: str | None     # "They need the doctor's new prescription"

async def extract_result(chat, task):
    lines = []
    for turn in chat.get_history():
        text = "".join(p.text or "" for p in turn.parts)
        if text:
            lines.append(f"{'Business' if turn.role == 'user' else 'Agent'}: {text}")
    transcript = "\n".join(lines)

    resp = await client.aio.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=f"Goal of the call: {task.goal}\n\nTranscript:\n{transcript}\n\n"
                 "Report what was learned. Use only facts stated in the transcript.",
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=CallResult,
        ),
    )
    return resp.parsed, transcript      # a CallResult object

async def respond(websocket, chat, prompt, t0, latencies):
    first_token_ms = None
    try:
        async for chunk in await chat.send_message_stream(prompt):
            if not chunk.text:
                continue
            if first_token_ms is None:
                first_token_ms = (time.perf_counter() - t0) * 1000
                latencies.append(first_token_ms)
            await websocket.send_text(json.dumps(
                {"type": "text", "token": chunk.text, "last": False}))
        await websocket.send_text(json.dumps({"type": "text", "token": "", "last": True}))
        total_ms = (time.perf_counter() - t0) * 1000
        print(f"Latency: first token {first_token_ms or 0:.0f} ms | full reply {total_ms:.0f} ms")
    except asyncio.CancelledError:
        print("Response generation was cancelled.")
        raise

    except Exception as e:
        print(f"Error during response generation: {e}")
        try:
            await websocket.send_text(json.dumps({
                "type": "text",
                "token": "Sorry, I had a small glitch. Could you say that again?",
                "last": True,
            }))
        except Exception as send_error:
            print(f"Error sending error message over WebSocket: {send_error}")
            # possible user hung up, so we can't send a message back. Just log and continue.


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
async def twiml_outbound(task_id: int):           # reads ?task_id=1 automatically
    task = TASKS.get(task_id)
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

@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    """WebSocket endpoint for real-time communication"""
    await websocket.accept()
    call_sid = None
    reply_task = None

    task_id = None
    task = None

    latencies = []

    def cancel_reply():
        if reply_task and not reply_task.done():
            reply_task.cancel()
    
    try:
        while True:
            data = await websocket.receive_text()
            message = json.loads(data)

            print(f"Received message: {message['type']}")
            
            
            if message["type"] == "setup":
                params = message.get("customParameters") or {}   # {} for inbound calls
    
                if not params:
                    # ignore inbound calls without customParameters (e.g., from Twilio's test console)
                    print("Warning: Received message without customParameters. Ignoring.")
                    break
    
                task_id = int(params.get("task_id"))  
                task = TASKS.get(task_id) if task_id else None
    
                call_sid = message["callSid"]
                print(f"Setup for call: {call_sid}")
                # Start a new chat session for this call using the new SDK
                sessions[call_sid] = client.aio.chats.create(
                    model="gemini-3.5-flash-lite",
                    config=types.GenerateContentConfig(
                        system_instruction=SYSTEM_PROMPT.format(
                            business_name=TASKS[task_id].business,
                            customer_name=TASKS[task_id].customer,
                            goal=TASKS[task_id].goal,
                            facts=TASKS[task_id].facts,
                        ),
                        # tools=[get_store_hours],
                    ),
                )
                
            elif message["type"] == "prompt":
                if not call_sid or call_sid not in sessions:
                    print(f"Error: Received prompt for unknown call_sid {call_sid}")
                    continue

                user_prompt = message["voicePrompt"]
                print(f"Processing prompt: {user_prompt}")
                
                chat_session = sessions[call_sid]

                cancel_reply()     # a new prompt replaces any old reply
                t0 = time.perf_counter()   # first line in the prompt branch
                reply_task = asyncio.create_task(
                    respond(websocket, chat_session, user_prompt, t0, latencies))
                
                print("Reply complete")

            elif message["type"] == "interrupt":
                print(f"Handling interruption for call {call_sid}.")
                cancel_reply()
                
            else:
                print(f"Unknown message type received: {message['type']}")
                
    except WebSocketDisconnect:
        print(f"WebSocket connection closed for call {call_sid}")
    finally:
        cancel_reply()
        chat = sessions.pop(call_sid, None)

        if task and chat:
            try:
                result, transcript = await extract_result(chat, task)
                task.status = "done" if result.outcome == "completed" else result.outcome
                task.result = result.answer
                print(f"Task {task.id} → {task.status}: {task.result}")
                with open("results.jsonl", "a", encoding="utf-8") as f:
                    f.write(json.dumps({"task_id": task.id, "call_sid": call_sid,
                                        **result.model_dump(), "transcript": transcript}) + "\n")
            except Exception as e:
                print(f"Result extraction failed for task {task.id}: {e}")

        if latencies:
            s = sorted(latencies)
            print(f"Call summary: {len(s)} turns | median first token {statistics.median(latencies):.0f} ms | worst {s[-1]:.0f} ms")

if __name__ == "__main__":
    print(f"Starting server on port {PORT}")
    print(f"WebSocket URL for Twilio: {WS_URL}")
    uvicorn.run(app, host="0.0.0.0", port=PORT)
