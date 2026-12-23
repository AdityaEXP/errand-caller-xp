import os, sys
from dotenv import load_dotenv
from twilio.rest import Client
from tasks import TASKS

load_dotenv()
client = Client(os.environ["TWILIO_ACCOUNT_SID"], os.environ["TWILIO_AUTH_TOKEN"])

NGROK_URL = os.environ["NGROK_URL"]


task = TASKS[int(sys.argv[1])]
call = client.calls.create(
    to=task.number,
    from_="+16672260377",
    url=f"https://{NGROK_URL}/twiml/outbound?task_id={task.id}",
    status_callback=f"https://{NGROK_URL}/call-status?task_id={task.id}",   # NEW
    status_callback_event=["completed"],                                     # NEW
    timeout=10,                                                              # NEW: ring for 25 s before no-answer
    time_limit=180,
)
print(f"Calling {task.number} for task {task.id}: {call.sid}")