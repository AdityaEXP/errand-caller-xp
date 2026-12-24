import os
import json
from datetime import datetime
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode

import asyncpg

from app.models import Task

_pool: asyncpg.Pool | None = None

# Columns callers may write. Keys are interpolated into SQL, so only these are allowed.
TASK_COLUMNS = {
    "contact_id", "goal", "constraints", "facts", "status", "attempts", "max_attempts",
    "next_attempt_at", "result", "last_call_sid",
}
CALL_COLUMNS = {
    "task_id", "call_status", "duration_s", "transcript", "outcome", "answer", "follow_up",
}

# tasks joined with its contact and user, shaped for _task()
_TASK_SELECT = """
    SELECT t.id, u.name AS customer, c.name AS business, c.number,
           t.goal, t.facts, t.status
    FROM {source} t
    JOIN contacts c ON c.id = t.contact_id
    JOIN users u ON u.id = t.user_id
"""


def _dsn() -> str:
    """DATABASE_URL without channel_binding, which Neon adds but asyncpg rejects."""
    parts = urlsplit(os.environ["DATABASE_URL"])
    query = [(k, v) for k, v in parse_qsl(parts.query) if k != "channel_binding"]
    return urlunsplit(parts._replace(query=urlencode(query)))


async def _init_conn(conn):
    # jsonb columns take and return plain dicts/lists
    await conn.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")


async def connect():
    global _pool
    _pool = await asyncpg.create_pool(_dsn(), min_size=1, max_size=5, init=_init_conn)
    await _pool.fetchval("SELECT 1")                  # fail fast on a bad URL or password
    print("Postgres connected")


async def close():
    if _pool:
        await _pool.close()


def pool() -> asyncpg.Pool:
    return _pool


def _task(row) -> Task:
    return Task(
        id=row["id"],
        customer=row["customer"],
        business=row["business"],
        number=row["number"],
        goal=row["goal"],
        facts=row["facts"],
        status=row["status"],
    )


def _check(fields: dict, allowed: set, table: str):
    bad = set(fields) - allowed
    if bad:
        raise ValueError(f"Unknown {table} column(s): {sorted(bad)}")


async def save_call(call_sid: str, fields: dict):
    """One row per call. finish_call and /call-status both add fields to it."""
    fields = {k: v for k, v in fields.items() if k != "call_sid"}
    dropped = set(fields) - CALL_COLUMNS
    if dropped:
        print(f"save_call: ignoring fields with no column: {sorted(dropped)}")
    fields = {k: v for k, v in fields.items() if k in CALL_COLUMNS}

    cols = list(fields)
    names = ", ".join(["call_sid", *cols])
    params = ", ".join(f"${i}" for i in range(1, len(cols) + 2))
    updates = ", ".join([*(f"{c} = EXCLUDED.{c}" for c in cols), "updated_at = now()"])
    await _pool.execute(
        f"INSERT INTO calls ({names}) VALUES ({params}) "
        f"ON CONFLICT (call_sid) DO UPDATE SET {updates}",
        call_sid, *fields.values(),
    )


async def get_task(task_id: int) -> Task | None:
    """Load a task and its contact, returned as the Task your call code already uses."""
    row = await _pool.fetchrow(_TASK_SELECT.format(source="tasks") + " WHERE t.id = $1", task_id)
    return _task(row) if row else None


async def update_task(task_id: int, fields: dict):
    _check(fields, TASK_COLUMNS, "tasks")
    cols = list(fields)
    sets = ", ".join([*(f"{c} = ${i}" for i, c in enumerate(cols, start=2)), "updated_at = now()"])
    await _pool.execute(f"UPDATE tasks SET {sets} WHERE id = $1", task_id, *fields.values())


async def claim_due_task(now: datetime) -> Task | None:
    """Atomically take the next pending task that is due, marking it 'calling'.

    SKIP LOCKED lets several workers poll at once without claiming the same task.
    """
    row = await _pool.fetchrow(
        """
        WITH claimed AS (
            UPDATE tasks
            SET status = 'calling', attempts = attempts + 1, updated_at = now()
            WHERE id = (
                SELECT id FROM tasks
                WHERE status = 'pending'
                  AND next_attempt_at <= $1
                  AND attempts < max_attempts
                ORDER BY next_attempt_at
                FOR UPDATE SKIP LOCKED
                LIMIT 1
            )
            RETURNING *
        )
        """ + _TASK_SELECT.format(source="claimed"),
        now,
    )
    return _task(row) if row else None
