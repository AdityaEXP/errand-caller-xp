-- Postgres schema (Neon). Safe to run more than once.

CREATE TABLE IF NOT EXISTS users (
    id          serial PRIMARY KEY,
    name        text NOT NULL,
    language    text NOT NULL DEFAULT 'en',
    notify_to   text,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS contacts (
    id        serial PRIMARY KEY,
    user_id   int NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name      text NOT NULL,
    number    text NOT NULL,
    timezone  text NOT NULL DEFAULT 'UTC',
    hours     jsonb            -- {"mon": [["11:00", "22:00"]], ...}
);

CREATE TABLE IF NOT EXISTS tasks (
    id               serial PRIMARY KEY,
    user_id          int NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    contact_id       int NOT NULL REFERENCES contacts(id),
    goal             text NOT NULL,
    constraints      text,
    facts            text NOT NULL DEFAULT '',
    status           text NOT NULL DEFAULT 'pending',
    attempts         int NOT NULL DEFAULT 0,
    max_attempts     int NOT NULL DEFAULT 3,
    next_attempt_at  timestamptz,
    result           jsonb,
    last_call_sid    text,
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS tasks_status_next_attempt_idx ON tasks (status, next_attempt_at);

CREATE TABLE IF NOT EXISTS calls (
    call_sid     text PRIMARY KEY,
    task_id      int REFERENCES tasks(id) ON DELETE CASCADE,
    call_status  text,
    duration_s   int,
    transcript   text,
    outcome      text,
    answer       text,
    follow_up    text,
    created_at   timestamptz NOT NULL DEFAULT now(),
    updated_at   timestamptz NOT NULL DEFAULT now()
);
