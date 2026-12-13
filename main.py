import os
import json
import uvicorn
import asyncio
from google import genai
from google.genai import types
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import Response
from dotenv import load_dotenv
from tools import get_store_hours

# Load environment variables from .env file
load_dotenv()

# --- Configuration ---
PORT = int(os.getenv("PORT", "8000"))
DOMAIN = os.getenv("NGROK_URL") 
if not DOMAIN:
    raise ValueError("NGROK_URL environment variable not set.")
WS_URL = f"wss://{DOMAIN}/ws"

# Updated greeting to reflect the new model
WELCOME_GREETING = "Hi! I am a voice assistant powered by Twilio and Google Gemini. Ask me anything!"

# System prompt for Gemini
# Gemini works well with a direct instruction like this.
SYSTEM_PROMPT = """You are a helpful and friendly voice assistant. This conversation is happening over a phone call, so your responses will be spoken aloud. 
Please adhere to the following rules:
1. Provide clear, concise, and direct answers.
2. Spell out all numbers (e.g., say 'one thousand two hundred' instead of 1200).
3. Do not use any special characters like asterisks, bullet points, or emojis.
4. Keep the conversation natural and engaging.
5. When asked about store hours, use the get_store_hours tool. Never guess store hours."""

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

async def respond(websocket, chat, prompt):
    """Helper function to get a response from Gemini and send it back over WebSocket"""
    try:
        async for chunk in await chat.send_message_stream(prompt):
            if not chunk.text: continue          # skip empty or tool-call chunks

            await websocket.send_text(json.dumps({
                "type": "text",
                "token": chunk.text,
                "last": False,
            }))

            print(f"Sent chunk: {chunk.text}")

        # reply finished: tell Twilio, no new Gemini call
        await websocket.send_text(json.dumps({
            "type": "text",
            "token": "",
            "last": True,
        }))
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
    <ConversationRelay url="{WS_URL}" welcomeGreeting="{WELCOME_GREETING}" ttsProvider="ElevenLabs" voice="FGY2WhTYpPnrIDTdsKH5" />
    </Connect>
    </Response>"""
    
    return Response(content=xml_response, media_type="text/xml")

@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    """WebSocket endpoint for real-time communication"""
    await websocket.accept()
    call_sid = None
    reply_task = None

    def cancel_reply():
        if reply_task and not reply_task.done():
            reply_task.cancel()
    
    try:
        while True:
            data = await websocket.receive_text()
            message = json.loads(data)
            
            if message["type"] == "setup":
                call_sid = message["callSid"]
                print(f"Setup for call: {call_sid}")
                # Start a new chat session for this call using the new SDK
                sessions[call_sid] = client.aio.chats.create(
                    model="gemini-3.5-flash-lite",
                    config=types.GenerateContentConfig(
                        system_instruction=SYSTEM_PROMPT,
                        tools=[get_store_hours],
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
                reply_task = asyncio.create_task(
                    respond(websocket, chat_session, message["voicePrompt"]))
                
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
        sessions.pop(call_sid, None)

if __name__ == "__main__":
    print(f"Starting server on port {PORT}")
    print(f"WebSocket URL for Twilio: {WS_URL}")
    uvicorn.run(app, host="0.0.0.0", port=PORT)
