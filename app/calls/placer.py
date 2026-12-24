import asyncio

from twilio.rest import Client

from app import db
from app.config import DOMAIN, TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_NUMBER

twilio_client = Client(TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN)


async def place_call(task_id: int) -> str | None:
    """Dial the task's number through Twilio. Returns the call SID, or None if there is no such task."""
    task = await db.get_task(task_id)
    if task is None:
        return None
    call = await asyncio.to_thread(
        twilio_client.calls.create,
        to=task.number,
        from_=TWILIO_NUMBER,
        url=f"https://{DOMAIN}/twiml/outbound?task_id={task_id}",
        status_callback=f"https://{DOMAIN}/call-status?task_id={task_id}",
        status_callback_event=["completed"],
        timeout=25,
        time_limit=180,
    )
    await db.update_task(task_id, {"last_call_sid": call.sid})
    return call.sid
