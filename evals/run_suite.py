"""Run every scenario against the real /ws endpoint.

Usage (from the project root):  python evals/run_suite.py <label> [runs_per_scenario] [scenario prefixes, e.g. 01,03]
Writes results_<label>.json and server_<label>.log into results/.
"""
import asyncio
import contextlib
import json
import os
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, os.getcwd())
sys.path.insert(0, str(HERE))
from dotenv import load_dotenv
load_dotenv(".env")

import uvicorn
import websockets

from app import db
from scenarios import SCENARIOS

LABEL = sys.argv[1]
RUNS = int(sys.argv[2]) if len(sys.argv) > 2 else 2
# Optional 3rd arg: comma-separated scenario prefixes to run, e.g. "01,03"
ONLY = sys.argv[3].split(",") if len(sys.argv) > 3 else None
PORT = 8000
TASKS_FILE = HERE / "tasks.json"
MARK = "sim:test"     # contacts.number for every test contact; used for cleanup


async def ensure_tasks():
    """Create one task per scenario (once). next_attempt_at stays NULL so no worker ever dials them."""
    ids = json.loads(TASKS_FILE.read_text()) if TASKS_FILE.exists() else {}
    if all(s["key"] in ids for s in SCENARIOS):
        return ids
    p = db.pool()
    async with p.acquire() as c, c.transaction():
        for s in SCENARIOS:
            if s["key"] in ids:
                continue
            uid = await c.fetchval("INSERT INTO users (name) VALUES ($1) RETURNING id", s["customer"])
            cid = await c.fetchval(
                "INSERT INTO contacts (user_id, name, number) VALUES ($1,$2,$3) RETURNING id",
                uid, s["business"], MARK)
            ids[s["key"]] = await c.fetchval(
                "INSERT INTO tasks (user_id, contact_id, goal, facts) VALUES ($1,$2,$3,$4) RETURNING id",
                uid, cid, s["goal"], s["facts"])
    TASKS_FILE.write_text(json.dumps(ids, indent=2))
    return ids


async def recv_reply(ws, timeout=30):
    """Collect one agent reply. Returns (text, ended)."""
    text = ""
    while True:
        msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=timeout))
        if msg["type"] == "end":
            return text, True
        if msg["type"] == "text":
            text += msg["token"]
            if msg.get("last"):
                return text, False


def is_recap_question(reply):
    return "?" in reply and bool(re.search(
        r"(is that (all )?(right|correct)|did i get (that|everything|it) right|does that sound (right|correct)|can you confirm (that|this))",
        reply, re.I))


async def maybe_end(ws, wait=4.5):
    with contextlib.suppress(asyncio.TimeoutError):
        msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=wait))
        return msg["type"] == "end"
    return False


async def run_one(s, task_id, run_no):
    sid = f"TEST-{LABEL}-{s['key']}-{run_no}"
    # A row left by an earlier run with the same id would be read as this call's result.
    await db.pool().execute("DELETE FROM calls WHERE call_sid=$1", sid)
    turns, agent, business, errors = [], [], [], []
    ended = False
    script = s["script"]
    t_start = time.perf_counter()
    async with websockets.connect(f"ws://127.0.0.1:{PORT}/ws") as ws:
        await ws.send(json.dumps({"type": "setup", "callSid": sid,
                                  "customParameters": {"task_id": str(task_id)}}))
        i = 0
        queue = list(script)          # business lines still to say; the recap reply can replace the rest
        recaps, bye_sent = 0, False
        while not ended:
            if i >= len(queue):
                if bye_sent:
                    break
                queue.append("Okay, bye.")   # the agent is still talking; let it wrap up once
                bye_sent = True
            line = queue[i]
            if isinstance(line, tuple) and line[0] == "hangup":
                turns.append(("Business", "[hangs up]"))
                break                       # leaving the `async with` closes the socket, like a hang-up
            line = line[1] if isinstance(line, tuple) else line
            business.append(line)
            turns.append(("Business", line))
            await ws.send(json.dumps({"type": "prompt", "voicePrompt": line, "lang": "en-US", "last": True}))
            nxt = queue[i + 1] if i + 1 < len(queue) else None
            try:
                if isinstance(nxt, tuple) and nxt[0] == "interrupt":
                    # Cut the agent off a few tokens into its reply.
                    heard = ""
                    while len(heard) < 25:
                        msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=30))
                        if msg["type"] == "text":
                            heard += msg["token"]
                            if msg.get("last"):
                                break
                    await ws.send(json.dumps({"type": "interrupt", "utteranceUntilInterrupt": heard}))
                    with contextlib.suppress(asyncio.TimeoutError):
                        while True:          # drain tokens already in flight
                            await asyncio.wait_for(ws.recv(), timeout=0.7)
                    agent.append(heard + " [cut off]")
                    turns.append(("Agent", heard + " [cut off]"))
                else:
                    reply, ended = await recv_reply(ws)
                    reply = reply.strip()
                    if reply:
                        agent.append(reply)
                        turns.append(("Agent", reply))
                    if not ended:
                        ended = await maybe_end(ws)
                    if not ended and is_recap_question(reply) and recaps < 3:
                        # The agent recapped and asked to confirm: answer that instead of the next script line.
                        fn = s.get("recap_reply")
                        new = fn(reply, business) if (fn and recaps == 0) else ["Yes, that's right."]
                        queue = queue[: i + 1] + new
                        recaps += 1
            except asyncio.TimeoutError:
                errors.append(f"timeout after business line {i}")
                break
            i += 1
    duration = time.perf_counter() - t_start

    row = None
    for _ in range(80):
        row = await db.pool().fetchrow(
            "SELECT outcome, answer, follow_up, transcript FROM calls WHERE call_sid=$1", sid)
        if row and row["outcome"]:
            break
        await asyncio.sleep(0.5)
    row = dict(row) if row else {}

    checks = []
    for name, fn in s["checks"]:
        try:
            ok = bool(fn(agent, business))
        except Exception as e:
            ok = False
            name += f" (check error: {e})"
        checks.append({"check": name, "pass": ok})
    checks.append({"check": f"outcome in {sorted(s['expect'])}", "pass": row.get("outcome") in s["expect"]})
    if not s.get("business_hangs_up"):
        checks.append({"check": "agent hung up with [END]", "pass": ended})
    if s.get("recap_reply"):
        checks.append({"check": "agent asked to confirm its recap before ending",
                       "pass": any(is_recap_question(a) for a in agent)})
    checks.append({"check": "no [END] text spoken", "pass": not any("[END" in a for a in agent)})
    if s.get("answer_should_mention"):
        checks.append({"check": f"answer mentions /{s['answer_should_mention']}/",
                       "pass": bool(re.search(s["answer_should_mention"], row.get("answer") or "", re.I))})
    return {
        "scenario": s["key"], "run": run_no, "call_sid": sid, "task_id": task_id,
        "turns": turns, "ended_by_agent": ended, "errors": errors, "duration_s": round(duration, 1),
        "outcome": row.get("outcome"), "answer": row.get("answer"), "follow_up": row.get("follow_up"),
        "saved_transcript": row.get("transcript"),
        "checks": checks, "passed": all(c["pass"] for c in checks),
    }


async def main():
    log = open(HERE / "results" / f"server_{LABEL}.log", "w", encoding="utf-8")
    from app.main import app
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning"))
    real_stdout = sys.stdout
    sys.stdout = log                         # server prints go to the log
    srv = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.1)

    ids = await ensure_tasks()
    sem = asyncio.Semaphore(5)

    async def guarded(s, r):
        async with sem:
            try:
                return await run_one(s, ids[s["key"]], r)
            except Exception as e:
                return {"scenario": s["key"], "run": r, "passed": False, "errors": [repr(e)], "checks": []}

    picked = [s for s in SCENARIOS if not ONLY or s["key"][:2] in ONLY]
    results = await asyncio.gather(*(guarded(s, r) for s in picked for r in range(1, RUNS + 1)))
    server.should_exit = True
    await srv
    sys.stdout = real_stdout
    log.close()

    (HERE / "results" / f"results_{LABEL}.json").write_text(json.dumps(results, indent=2, default=str), encoding="utf-8")
    for r in results:
        bad = [c["check"] for c in r["checks"] if not c["pass"]]
        print(f"{'PASS' if r['passed'] else 'FAIL'} {r['scenario']} #{r['run']} outcome={r.get('outcome')} "
              f"{'' if not bad else 'failed: ' + '; '.join(bad)} {r.get('errors') or ''}")
    print(f"\n{sum(r['passed'] for r in results)}/{len(results)} calls passed all checks")


asyncio.run(main())
