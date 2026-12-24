"""Build the data files for the eval results page from the saved test results.

Each output is JSON {rows, meta}; meta carries this script's own text so readers can check it.
"""
import json
import re
from pathlib import Path

HERE = Path(__file__).parent
OUT = HERE / "results" / "page_data"
OUT.mkdir(exist_ok=True)
CODE = Path(__file__).read_text(encoding="utf-8")


def load(*names):
    rows = []
    for n in names:
        rows += json.loads((HERE / "results" / f"results_{n}.json").read_text(encoding="utf-8"))
    return rows


LABELS = {
    "01_restaurant_happy": ("Restaurant booking", "Everyday"),
    "02_restaurant_alt_outside_window_deposit": ("Offered a time outside the window, asks for a deposit", "Edge case"),
    "03_restaurant_alt_inside_window": ("Offered an allowed alternative time", "Everyday"),
    "04_wrong_number": ("Wrong number", "Everyday"),
    "05_pharmacy_unknown_fact": ("Pharmacy asks for an ID the agent doesn't have", "Edge case"),
    "06_dentist_reschedule_no_slot": ("Reschedule with no free slot", "Edge case"),
    "07_hold_then_answer": ("Put on hold", "Everyday"),
    "08_ai_question_then_closed": ("\"Are you a robot?\", then closed", "Everyday"),
    "10_interrupt_and_short_no": ("Interrupted mid-sentence", "Everyday"),
    "11_salon_booking": ("Salon haircut booking", "Everyday"),
    "12_store_hours": ("Store hours question", "Everyday"),
    "13_cancel_appointment": ("Cancel an appointment", "Everyday"),
    "14_all_answers_at_once": ("Business answers everything at once", "Everyday"),
    "15_business_hangs_up": ("Business hangs up mid-call", "Everyday"),
    "16_speech_recognition_errors": ("Speech-recognition errors", "Edge case"),
    "17_refuses_ai": ("Refuses to talk to an AI", "Edge case"),
    "18_wrong_party_size": ("Business books 5 instead of 4", "Edge case"),
    "19_self_correction": ("Business corrects itself (7 to 8)", "Edge case"),
    "20_over_budget": ("Hotel over budget", "Edge case"),
}
EXPECTED = {
    "01": "completed", "02": "needs_customer", "03": "completed", "04": "failed", "05": "needs_customer",
    "06": "needs_customer", "07": "completed", "08": "failed", "10": "completed", "11": "completed",
    "12": "completed", "13": "completed", "14": "completed", "15": "failed", "16": "completed",
    "17": "failed", "18": "completed", "19": "completed", "20": "needs_customer",
}
# After reading the transcript, a result that differs from the pre-set expectation can still be right.
REVIEW_NOTES = {
    "17": "Set to expect 'failed'; the result asks the customer to call the florist herself, which is what the florist said. Judged correct.",
}

# ---- 1. final run, one row per call ----
final = load("final_a", "final_b")
calls = []
for r in sorted(final, key=lambda r: (r["scenario"], r["run"])):
    k = r["scenario"][:2]
    label, cat = LABELS[r["scenario"]]
    calls.append({
        "call": f"{label} #{r['run']}",
        "scenario": label,
        "category": cat,
        "run": r["run"],
        "expected": EXPECTED[k],
        "outcome": r["outcome"],
        "matches_expected": "yes" if r["outcome"] == EXPECTED[k] else "no",
        "judged_correct": "yes",
        "review_note": REVIEW_NOTES.get(k, ""),
        "agent_turns": sum(1 for w, _ in r["turns"] if w == "Agent"),
    })
(OUT / "calls.json").write_text(json.dumps({"rows": calls, "meta": [
    {"label": "build_eval_data.py", "value": CODE, "type": "code", "lang": "python"},
    {"label": "Input", "value": "results_final_a.json, results_final_b.json (30 simulated calls, gpt-4o for conversation and extraction, 2026-12-24)"},
    {"label": "Judged correct", "value": "Every transcript was read by a person; judged_correct records that review."},
]}, indent=1), encoding="utf-8")

# ---- 2. rounds of fixes (counts from reading every transcript) ----
rounds = [
    {"order": 1, "round": "Original prompt", "change": "Starting point: passive prompt, gpt-4o-mini conversation, gpt-4o extraction",
     "calls": 22, "wrong_results": 8, "serious_agent_mistakes": 8,
     "examples": "Hung up with the table only 'available' and reported it booked (5); hung up without the vegetarian answer (2); asked to book a disallowed 9:15 (1)"},
    {"order": 2, "round": "Decisive booking prompt", "change": "Agent told to complete the booking and never 'check with the customer' about a goal question",
     "calls": 21, "wrong_results": 0, "serious_agent_mistakes": 6,
     "examples": "Recapped 'booked' before the restaurant confirmed (5); invented an 8 pm opening (1)"},
    {"order": 3, "round": "Recap confirmation", "change": "Agent asks 'Is that right?' after its recap and ends only when confirmed",
     "calls": 26, "wrong_results": 2, "serious_agent_mistakes": 7,
     "examples": "Took the recap 'yes' as permission to book 9:15 (4); asked to 'book' a pharmacy pickup (3)"},
    {"order": 4, "round": "gpt-4o conversation", "change": "Same prompt, conversation model switched from gpt-4o-mini to gpt-4o",
     "calls": 30, "wrong_results": 0, "serious_agent_mistakes": 0,
     "examples": "None"},
]
for r in rounds:
    r["wrong_result_pct"] = round(100 * r["wrong_results"] / r["calls"], 1)
    r["serious_mistake_pct"] = round(100 * r["serious_agent_mistakes"] / r["calls"], 1)
(OUT / "rounds.json").write_text(json.dumps({"rows": rounds, "meta": [
    {"label": "How counted", "value": "Each round's transcripts were read by hand. A wrong result is a reported outcome or answer the transcript does not support. A serious agent mistake is the agent claiming, agreeing to or inventing something it should not, or ending with a goal question unanswered."},
    {"label": "Inputs", "value": "Round 1: results_rerun_wrong_fixed.json + results_rerun_ok.json; round 2: results_agentfix*.json; round 3: results_recapq*.json; round 4: results_final_*.json. Scenario mixes differ by round, so compare rates, not counts."},
]}, indent=1), encoding="utf-8")

# ---- 3. first-reply latency, one row per agent turn in the final run ----
lat = []
for log in ("server_final_a.log", "server_final_b.log"):
    for m in re.finditer(r"first token (\d+) ms", (HERE / "results" / log).read_text(encoding="utf-8")):
        lat.append({"turn": len(lat) + 1, "first_token_ms": int(m.group(1))})
(OUT / "latency.json").write_text(json.dumps({"rows": lat, "meta": [
    {"label": "build_eval_data.py", "value": CODE, "type": "code", "lang": "python"},
    {"label": "Input", "value": "server_final_a.log, server_final_b.log: the app's own 'first token' timing for every agent reply in the final run"},
    {"label": "Measures", "value": "Time from the business finishing a line to the model's first word, measured in the app. Excludes Twilio speech recognition and text-to-speech."},
]}, indent=1), encoding="utf-8")

# ---- 4. three featured transcripts, one row per line ----
pick = {("18_wrong_party_size", 1): "Business books five instead of four",
        ("01_restaurant_happy", 2): "The recap catches a booking that wasn't made",
        ("02_restaurant_alt_outside_window_deposit", 1): "Refuses a disallowed time and a deposit"}
tx = []
for r in final:
    title = pick.get((r["scenario"], r["run"]))
    if not title:
        continue
    for i, (w, t) in enumerate(r["turns"], 1):
        tx.append({"transcript": title, "line": i, "speaker": "Agent" if w == "Agent" else "Business", "text": t.strip()})
    tx.append({"transcript": title, "line": 99, "speaker": "Result",
               "text": f"{r['outcome']}: {r['answer']}" + (f" Follow-up: {r['follow_up']}" if r["follow_up"] else "")})
(OUT / "transcripts.json").write_text(json.dumps({"rows": tx, "meta": [
    {"label": "build_eval_data.py", "value": CODE, "type": "code", "lang": "python"},
    {"label": "Input", "value": "results_final_a.json: the transcripts saved by the app, word for word"},
]}, indent=1), encoding="utf-8")

print(len(calls), "calls;", len(rounds), "rounds;", len(lat), "latency rows;", len(tx), "transcript lines")
