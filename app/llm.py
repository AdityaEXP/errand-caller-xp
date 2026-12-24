from openai import AsyncOpenAI

from app.config import EXTRACT_MODEL, OPENAI_API_KEY
from app.models import CallResult
from app.prompts import EXTRACT_PROMPT

client = AsyncOpenAI(api_key=OPENAI_API_KEY)


async def extract_result(task, transcript) -> CallResult:
    resp = await client.with_options(max_retries=3, timeout=30).chat.completions.parse(
        model=EXTRACT_MODEL,
        messages=[
            {"role": "system", "content": EXTRACT_PROMPT.format(
                business_name=task.business,
                customer_name=task.customer,
                goal=task.goal,
                facts=task.facts,
            )},
            {"role": "user", "content": transcript},
        ],
        response_format=CallResult,
        temperature=0,                       # same transcript -> same result
    )
    result = resp.choices[0].message.parsed
    if result is None:
        raise ValueError("Model returned no parsed result")
    return result
