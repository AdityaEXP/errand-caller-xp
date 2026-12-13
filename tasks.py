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
    )
}