import os, sys
from dotenv import load_dotenv
from twilio.rest import Client
from tasks import TASKS

load_dotenv()
client = Client(os.environ["TWILIO_ACCOUNT_SID"], os.environ["TWILIO_AUTH_TOKEN"])

task = TASKS[int(sys.argv[1])]
call = client.calls.create(
    to=task.number,
    from_="+16672260377",
    url=f"https://{os.environ['NGROK_URL']}/twiml/outbound?task_id={task.id}",
    time_limit=180,
)
print(f"Calling {task.number} for task {task.id}: {call.sid}")