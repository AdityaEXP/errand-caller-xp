from dataclasses import dataclass
from typing import Literal
from pydantic import BaseModel, Field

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


class CallResult(BaseModel):
    outcome: Literal["completed", "partial", "needs_customer", "failed"]
    answer: str = Field(description="What happened, written for the customer in one or two sentences.")
    follow_up: str | None = Field(description="The exact decision or action the customer must take, or null.")
