# AI calling agent with Twilio ConversationRelay and OpenAI (Python)

An AI agent that phones a business for a customer and gets an errand done: book a table, ask whether a prescription is ready, check store hours, cancel an appointment. When the call ends, it writes a short report for the customer: did it work, what was the answer, and is there anything the customer still has to decide.

It uses [Twilio Voice](https://www.twilio.com/en-us/voice) with [ConversationRelay](https://www.twilio.com/docs/voice/conversationrelay) for speech recognition and text-to-speech, [OpenAI](https://platform.openai.com/) for the conversation and the report, [FastAPI](https://fastapi.tiangolo.com/) for the server, and [Neon](https://neon.tech/) Postgres for tasks and call records.

## How it works

1. A **task** in the database says who the customer is, which business to call, the goal ("Book a table for 4 on Saturday at 7:30 pm, anything from 7:00 to 8:30 is fine, also ask about vegetarian mains"), and the facts the agent may share (booking name, callback number).
2. `POST /tasks/{id}/call` dials the business through Twilio.
3. When the business answers, Twilio fetches `/twiml/outbound`. The agent greets them ("Hi, I'm an AI assistant calling on behalf of Aditya. Is this Bella Notte Trattoria?") and Twilio opens a WebSocket to `/ws`, passing the task id.
4. Twilio turns what the business says into text and sends it over the WebSocket. The server streams it to the OpenAI conversation model and sends the reply back word by word, which Twilio speaks with ElevenLabs voices.
5. The agent works through the goal: it asks every question, books when the goal says to, and doesn't agree to anything the goal doesn't allow (a different time, a deposit). It says it will check with the customer instead. At the end it recaps and asks "Is that right?", and it hangs up only once the business confirms.
6. If the business talks over the agent, the server keeps only the part of the reply they actually heard. If the model takes more than 2 seconds to start, the agent says "One moment, please."
7. After the call, a second model reads the transcript and writes the report: an outcome (`completed`, `partial`, `needs_customer` or `failed`), a short answer for the customer, and any follow-up the customer needs to decide. The transcript and report are saved to `calls`, and the task gets its result.
8. Twilio's status callback (`/call-status`) records calls that were never answered: `no_answer`, `busy`, `failed`.

## Evaluation

We tested the agent on 30 simulated calls across 19 scenarios: everyday tasks (bookings, store hours, cancellations, being put on hold) and edge cases (a wrong party size, an offer the customer didn't allow, a business that refuses to talk to an AI). A script plays the business over the real `/ws` endpoint, so the server, prompts, models and database are all real. Only the phone audio is simulated.

With gpt-4o for both the conversation and the report, all 30 reports were correct when checked by hand against their transcripts. The median time to the agent's first word was 713 ms, and the AI cost about 1.8 cents a call.

- Results page with charts and transcripts: https://claude.ai/artifact/VKv5bYx8nzALYdfpce7YRs
- The scenarios, the runner and the saved results: [`evals/`](evals/README.md)

## Prerequisites

- Python 3.10+
- A Twilio account with a voice-capable phone number. To use the browser test phone, you also need a Twilio API key and secret.
- An OpenAI API key
- A Neon (or any Postgres) database
- [ngrok](https://ngrok.com/) or another way to expose your local server to the internet

## Setup

1. Install the dependencies, ideally in a virtual environment:

    ```bash
    pip install -r requirements.txt
    ```

2. Copy `.env.example` to `.env` and fill it in:

    | Variable | What it is |
    |---|---|
    | `OPEN_AI_API_KEY` | Your OpenAI API key |
    | `DATABASE_URL` | Postgres connection string (Neon's works as is) |
    | `NGROK_URL` | Your public domain, without `https://` |
    | `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN` | From the Twilio console |
    | `TWILIO_API_KEY`, `TWILIO_API_SECRET` | Only for the browser test phone |
    | `MODEL` | Conversation model. Defaults to `gpt-4o-mini`. The evaluation used `gpt-4o`, which made far fewer mistakes. |
    | `EXTRACT_MODEL` | Model that writes the report. Defaults to `gpt-4o`. |
    | `TTS_VOICE`, `PORT` | Optional: the ElevenLabs voice and the server port (default 8000) |

3. Set your Twilio number in `TWILIO_NUMBER` in `app/config.py`. Calls are placed from it.

4. Create the tables and a sample task:

    ```bash
    python seed.py
    ```

    This runs `schema.sql` (safe to run more than once) and adds a restaurant-booking task, printing its id. The sample contact's number is `client:aditya`, which rings the browser test phone instead of a real phone.

## Running a call

1. Expose port 8000 and put the domain in `NGROK_URL`:

    ```bash
    ngrok http 8000
    ```

2. Start the server:

    ```bash
    python -m app.main
    ```

3. To play the business yourself, open `https://<your ngrok domain>/phone` in a browser and click **Start phone**.

4. Place the call:

    ```bash
    curl -X POST https://<your ngrok domain>/tasks/<task id>/call
    ```

    The browser phone picks up and the agent starts talking. To call a real business, give the task's contact a real number in E.164 format (`+15551234567`). A Twilio trial account can only call verified numbers.

5. When you hang up, the server log shows the outcome and report. Both are saved in the `calls` and `tasks` tables.

## Project structure

- `app/main.py`: Creates the FastAPI app, connects to the database on startup and includes the routers. Run it with `python -m app.main`.
- `app/config.py`: Loads `.env` and holds every setting.
- `app/db.py`: The Postgres connection pool and all database functions.
- `app/models.py`: The `Task` and `CallResult` models.
- `app/prompts.py`: The agent's system prompt and the report prompt.
- `app/llm.py`: The OpenAI client and report writing.
- `app/calls/ws.py`: The `/ws` WebSocket: streaming replies, interruptions, the filler, ending the call and saving the report.
- `app/calls/routes.py`: TwiML for outbound calls, the status callback, and `POST /tasks/{id}/call`.
- `app/calls/placer.py`: Dials through Twilio.
- `app/calls/state.py`: Per-call conversation history.
- `app/dev/phone.py`: The `/phone` browser test phone and its `/token` endpoint.
- `evals/`: The simulated-call test suite and its saved results (see [`evals/README.md`](evals/README.md)).
- `schema.sql`, `seed.py`: The database schema, and a script that creates it and adds a sample task.

## Limits

- Calls are placed one at a time by hand. `db.claim_due_task` exists for a scheduler that retries tasks, but nothing calls it yet.
- `/twiml` (inbound calls) is left over from the original template. Inbound calls carry no task, so `/ws` ends them right away.
