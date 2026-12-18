from dataclasses import dataclass

@dataclass
class Task:
    id: int
    customer: str      # "Aditya"
    business: str      # "Sunrise Pharmacy"
    number: str        # "+91..." (your own phone for now)
    goal: str          # "Ask if the prescription refill is ready"
    facts: str         # "Name: Aditya Sah, DOB: 1 Jan 2006" (fake data)
    status: str = "pending"   # pending → calling → done / failed
    result: str = ""

import os
from dotenv import load_dotenv
load_dotenv()

TASKS = {
    1: Task(
        id=1,
        customer="Aditya",
        business="Sunrise Pharmacy",
        number=os.environ["MY_PHONE"],   # in .env, which is gitignored
        goal="Ask whether Aditya's prescription refill is ready for pickup. If not, ask when it will be ready.",
        facts="Name: Aditya Sah. Date of birth: 1 January 2006.",
    ),
    2: Task(
        id=2,
        customer="Aditya",
        business="Bella Notte Trattoria",
        number=os.environ["MY_PHONE"],
        goal=(
            "Book a table for 4 people this Saturday at 7:30 pm. "
            "Any time between 7:00 and 8:30 pm is fine; anything else, say you'll check with Aditya. "
            "Also ask whether they have vegetarian main courses. "
            "Never agree to a deposit or give card details; say you'll check with Aditya."
        ),
        facts="Booking name: Aditya Sah. Callback number: 555-0142. Party size: 4.",
    )
}