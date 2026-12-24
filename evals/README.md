# Evals

Simulated calls that test the agent end to end. A script plays the business: it connects to the real `/ws` endpoint the way Twilio ConversationRelay does, and sends typed lines in place of speech. The server, prompts, OpenAI models and Neon database are the real ones. After each call, the app writes its usual report (outcome, answer, follow-up), and the runner saves the transcript and report.

Results page: https://claude.ai/artifact/VKv5bYx8nzALYdfpce7YRs

## Files

- `scenarios.py`: 20 scenarios. Each one has a customer, business, goal, facts, the business's script, the expected outcome, and regex checks on what the agent says (for example, never says "booked" before the business confirms). Script steps can also interrupt the agent or hang up.
- `run_suite.py`: Starts the app on port 8000, creates any missing test tasks, runs the calls five at a time, and writes `results/results_<label>.json` and `results/server_<label>.log`.
- `tasks.json`: Maps each scenario to its task id in the database. Delete it to create new tasks in a different database.
- `extract_models.py`: Writes reports again from saved transcripts with other models, to compare report models without making new calls. It writes nothing to the database.
- `filler_test.py`: Checks that the "One moment, please" filler is sent and kept in the history.
- `build_eval_data.py`: Builds the results page's data files from the saved results into `results/page_data/`.
- `results/`: The final run (`final_a` and `final_b`, 30 calls, gpt-4o for both conversation and report), its server logs, and the cost estimate.

## Running

From the project root, with `.env` filled in and port 8000 free:

```
python evals/run_suite.py mylabel 1          # every scenario once
python evals/run_suite.py mylabel 2 01,18    # scenarios 01 and 18, twice each
```

Each call costs about 2 cents of OpenAI usage with gpt-4o. No Twilio calls are made.

The regex checks catch obvious slips. Whether a report is correct was judged by reading each transcript, which the runner can't do for you.

## Test data

Test contacts use the number `sim:test` and are never dialed. Call rows start with `TEST-`. To remove them:

```sql
DELETE FROM calls WHERE call_sid LIKE 'TEST-%';
DELETE FROM users WHERE id IN (SELECT user_id FROM contacts WHERE number = 'sim:test');
```

## Limits

- No real audio: speech-recognition errors are typed in by hand.
- The businesses follow scripts, and real people go off-script.
- 30 calls is a small sample.
