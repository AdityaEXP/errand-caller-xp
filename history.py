from dataclasses import dataclass, field
import os

from tasks import Task
import dotenv

dotenv.load_dotenv()

MODEL = os.getenv("MODEL", "gpt-4o-mini")

@dataclass
class CallState:
    call_sid: str
    task: Task
    system_prompt: str
    model: str = MODEL
    history: list = field(default_factory=list)      # list[dict] - {"role": ..., "content": ...}
    latencies: list = field(default_factory=list)     # first-token ms per turn
    cut_off: set = field(default_factory=set)

def text_of(content):
    return content["content"]

def turn(role, text):
    return {"role": role, "content": text}

def add_user(state, text):
    """Business spoke. Merge into the previous user turn if the agent never answered it."""
    if state.history and state.history[-1]["role"] == "user":
        state.history[-1] = turn("user", text_of(state.history[-1]) + " " + text)
    else:
        state.history.append(turn("user", text))

def set_model_heard(state, heard):
    heard = heard.strip()
    last_is_ai = state.history and state.history[-1]["role"] == "assistant"
    if last_is_ai and heard:
        state.history[-1] = turn("assistant", heard)
        state.cut_off.add(len(state.history) - 1)
    elif last_is_ai:
        state.history.pop()
        state.cut_off.discard(len(state.history))
    elif heard:
        state.history.append(turn("assistant", heard))
        state.cut_off.add(len(state.history) - 1)
