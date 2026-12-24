"""Unit check: a slow model triggers the filler, and the filler ends up in the saved history."""
import asyncio, json, os, sys, time
sys.path.insert(0, os.getcwd())
from dotenv import load_dotenv; load_dotenv(".env")
from types import SimpleNamespace as NS
from app.calls import ws as wsmod
from app.calls.state import CallState
from app.models import Task

class FakeWS:
    def __init__(self): self.sent = []
    async def send_text(self, t): self.sent.append(json.loads(t))

async def slow_stream():
    await asyncio.sleep(2.5)
    for piece in ["Sure, ", "I'll ", "wait."]:
        yield NS(choices=[NS(delta=NS(content=piece))])

async def fake_create(**kw): return slow_stream()

async def main():
    wsmod.client.chat.completions.create = fake_create
    st = CallState("TEST-filler", Task(0, "A", "B", "x", "g", "f"), "sys")
    st.history.append({"role": "user", "content": "hold on"})
    w = FakeWS()
    await wsmod.respond(w, st, time.perf_counter())
    spoken = "".join(m.get("token", "") for m in w.sent)
    print("spoken to caller:", repr(spoken))
    print("saved in history:", repr(st.history[-1]["content"]))
    assert st.history[-1]["content"].startswith("One moment, please."), "filler missing from history"
    print("PASS filler is spoken and saved")
asyncio.run(main())
