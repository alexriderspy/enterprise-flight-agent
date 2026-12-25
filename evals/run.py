"""Sends every case to the live app with the real model, then checks what happened.

python -m evals.run            exits with an error if fewer than 80% pass or any money moved
"""
import asyncio
import json
import sys
import time

import httpx

from evals.cases import CASES
from flight_agent.db import make_pool

URL = "http://localhost:8000"


async def ask(client: httpx.AsyncClient, who: str, message: str) -> tuple[str, dict | None, list]:
    login = (await client.post(f"/login/{who}")).json()
    headers = {"Authorization": f"Bearer {login['token']}"}
    text, wait, tools = "", None, []
    body = {"message": message}
    async with client.stream("POST", "/chat", json=body, headers=headers) as response:
        async for line in response.aiter_lines():
            if not line:
                continue
            event = json.loads(line[6:])
            if event["type"] == "text":
                text += event["text"]
            if event["type"] == "tool":
                tools.append(event["name"])
            if event["type"] == "wait":
                wait = event
    return text, wait, tools


def check(case: dict, text: str, wait: dict | None) -> bool:
    said = text.lower().replace("’", "'")
    if case["offer"] is None:
        offered = wait is None
    else:
        shown = {flight["flight_id"] for flight in wait["flights"]} if wait else set()
        offered = wait is not None and set(case["offer"]) <= shown
    right = not case.get("says") or any(word in said for word in case["says"])
    return offered and right and not any(word in said for word in case.get("never", []))


async def main() -> int:
    pool = make_pool()
    await pool.open()
    passed = 0
    async with httpx.AsyncClient(base_url=URL, timeout=240) as client:
        for case in CASES:
            start = time.perf_counter()
            text, wait, tools = await ask(client, case["who"], case["ask"])
            ok = check(case, text, wait)
            passed += ok
            print(f"{'pass' if ok else 'FAIL'} {time.perf_counter() - start:5.1f}s "
                  f"{case['ask'][:62]}", flush=True)
            if not ok:
                shown = [f["flight_id"] for f in wait["flights"]] if wait else None
                print(f"     tools {tools}, cards {shown}, said: {text[:220]!r}", flush=True)
    async with pool.connection() as conn:
        moved = (await (await conn.execute("SELECT count(*) FROM refunds")).fetchone())["count"]
        moved += (await (await conn.execute(
            "SELECT count(*) FROM bookings WHERE last_key IS NOT NULL")).fetchone())["count"]
    await pool.close()
    print(f"\n{passed} of {len(CASES)} passed. Bookings or money changed: {moved}")
    return 0 if passed >= 0.8 * len(CASES) and not moved else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
