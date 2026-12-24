import os
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

# --- Configuration ---
PORT = int(os.getenv("PORT", "8000"))
DOMAIN = os.getenv("NGROK_URL") 
MODEL = os.getenv("MODEL", "gpt-4o-mini")                    # the live conversation: speed matters
EXTRACT_MODEL = os.getenv("EXTRACT_MODEL", "gpt-4o")          # the result after hang-up: accuracy matters

VOICE = os.getenv("TTS_VOICE", "21m00Tcm4TlvDq8ikWAM-v4")

if not DOMAIN:
    raise ValueError("NGROK_URL environment variable not set.")
WS_URL = f"wss://{DOMAIN}/ws"

# Updated greeting to reflect the new model
WELCOME_GREETING = "Hi! I am a voice assistant powered by Twilio. Ask me anything!"

# --- OpenAI API Initialization ---
OPENAI_API_KEY = os.getenv("OPEN_AI_API_KEY")
if not OPENAI_API_KEY:
    raise ValueError("OPEN_AI_API_KEY environment variable not set.")

# --- Twilio ---
TWILIO_ACCOUNT_SID = os.environ["TWILIO_ACCOUNT_SID"]
TWILIO_AUTH_TOKEN = os.environ["TWILIO_AUTH_TOKEN"]
TWILIO_API_KEY = os.getenv("TWILIO_API_KEY")
TWILIO_API_SECRET = os.getenv("TWILIO_API_SECRET")
TWILIO_NUMBER = "+16672260377"
