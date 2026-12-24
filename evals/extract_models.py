"""Re-run only the result extraction on saved transcripts with different models. Writes nothing to the DB."""
import asyncio, json, os, sys
from pathlib import Path
from collections import Counter
HERE = Path(__file__).parent
sys.path.insert(0, os.getcwd()); sys.path.insert(0, str(HERE))
from dotenv import load_dotenv
load_dotenv(".env")
from app import db
from app.llm import client
from app.models import CallResult
from app.prompts import EXTRACT_PROMPT
from scenarios import SCENARIOS

EXPECT = {s["key"]: s["expect"] for s in SCENARIOS}
MODELS = sys.argv[2:] or ["gpt-4o-mini", "gpt-4.1-mini", "gpt-4o", "gpt-4.1"]


async def extract(model, task, transcript):
    resp = await client.with_options(max_retries=3, timeout=60).chat.completions.parse(
        model=model,
        messages=[{"role": "system", "content": EXTRACT_PROMPT.format(
            business_name=task.business, customer_name=task.customer, goal=task.goal, facts=task.facts)},
            {"role": "user", "content": transcript}],
        response_format=CallResult, temperature=0)
    return resp.choices[0].message.parsed


async def main():
    await db.connect()
    results = json.loads((HERE / "results" / f"results_{sys.argv[1]}.json").read_text(encoding="utf-8"))
    tasks = {r["task_id"]: await db.get_task(r["task_id"]) for r in results}
    out = {}
    for model in MODELS:
        try:
            parsed = await asyncio.gather(*(extract(model, tasks[r["task_id"]], r["saved_transcript"]) for r in results))
        except Exception as e:
            print(f"{model}: error {e}"); continue
        rows = []
        for r, p in zip(results, parsed):
            ok = p.outcome in EXPECT[r["scenario"]]
            rows.append({"scenario": r["scenario"], "run": r["run"], "outcome": p.outcome, "ok": ok,
                         "answer": p.answer, "follow_up": p.follow_up})
        out[model] = rows
        bad = Counter(x["scenario"] for x in rows if not x["ok"])
        print(f"{model}: {sum(x['ok'] for x in rows)}/{len(rows)} outcomes correct  wrong: {dict(bad)}")
    (HERE / "results" / f"extract_models_{sys.argv[1]}.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    await db.close()

asyncio.run(main())
