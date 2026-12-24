import asyncio
from datetime import datetime, timezone
from pathlib import Path
from dotenv import load_dotenv
load_dotenv()
from app import db

OPEN = [["11:00", "22:00"]]
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


async def main():
    await db.connect()
    pool = db.pool()
    await pool.execute(Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"))

    async with pool.acquire() as conn, conn.transaction():
        user_id = await conn.fetchval(
            "INSERT INTO users (name, language) VALUES ($1, $2) RETURNING id",
            "Aditya", "en",
        )
        contact_id = await conn.fetchval(
            "INSERT INTO contacts (user_id, name, number, timezone, hours) "
            "VALUES ($1, $2, $3, $4, $5) RETURNING id",
            user_id, "Bella Notte Trattoria", "client:aditya", "America/New_York",
            {day: OPEN for day in DAYS},
        )
        task_id = await conn.fetchval(
            "INSERT INTO tasks (user_id, contact_id, goal, facts, next_attempt_at) "
            "VALUES ($1, $2, $3, $4, $5) RETURNING id",
            user_id, contact_id,
            "Book a table for 4 people this Saturday at 7:30 pm. Any time between 7:00 and 8:30 pm is fine; anything else, say you'll check with Aditya. Also ask whether they have vegetarian main courses. Never agree to a deposit or give card details; say you'll check with Aditya.",
            "Booking name: Aditya Sah. Callback number: 555-0142. Party size: 4.",
            datetime.now(timezone.utc),
        )

    print("Task id:", task_id)
    await db.close()

asyncio.run(main())
