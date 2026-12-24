# testing call
from twilio.jwt.access_token import AccessToken
from twilio.jwt.access_token.grants import VoiceGrant
from fastapi.responses import HTMLResponse
from fastapi import APIRouter

from app.config import TWILIO_ACCOUNT_SID, TWILIO_API_KEY, TWILIO_API_SECRET

router = APIRouter()


@router.get("/token")
def token():
    t = AccessToken(
        TWILIO_ACCOUNT_SID,
        TWILIO_API_KEY,
        TWILIO_API_SECRET,
        identity="aditya",
        ttl=3600,
    )
    t.add_grant(VoiceGrant(incoming_allow=True))
    return {"token": t.to_jwt()}

@router.get("/phone", response_class=HTMLResponse)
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
