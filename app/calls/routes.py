from xml.sax.saxutils import quoteattr

from fastapi import APIRouter, HTTPException, Request, Response

from app import db
from app.calls.placer import place_call
from app.config import VOICE, WELCOME_GREETING, WS_URL

router = APIRouter()


@router.post("/twiml")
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

@router.post("/twiml/outbound")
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

@router.post("/call-status")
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


@router.post("/tasks/{task_id}/call")
async def call_task(task_id: int):
    call_sid = await place_call(task_id)
    if call_sid is None:
        return Response(status_code=404)
    return {"call_sid": call_sid}
