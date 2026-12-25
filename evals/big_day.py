"""Cancel a whole day of flights and send 300 passengers in at the same moment.

Run it with MODEL=scripted. It tests the system around the model.
    python -m evals.big_day
"""
import asyncio
import os
import sys
import time
from collections import Counter

import httpx

from flight_agent.db import make_pool

URL = os.environ.get("APP_URL", "http://localhost:8000")
ROUTES, PER_ROUTE = 10, 30
SEATS = [1, 4, 8, 10]  # the replacement flights on every route, soonest first

SETUP = f"""
DELETE FROM refunds; DELETE FROM waits; DELETE FROM runs;
DELETE FROM checkpoint_writes; DELETE FROM checkpoint_blobs; DELETE FROM checkpoints;
DELETE FROM bookings WHERE pnr LIKE 'BD%'; DELETE FROM flights WHERE id >= 1000;
DELETE FROM people WHERE name LIKE 'p%';
INSERT INTO people SELECT 'p' || n, 'passenger' FROM generate_series(0, {ROUTES * PER_ROUTE - 1}) n;
INSERT INTO flights SELECT 1000 + r * 10, 'ZZ ' || 1000 + r * 10, 'A' || r, 'B' || r,
  now() + interval '3 hours', now() + interval '5 hours', 6000, 0, 'scheduled'
  FROM generate_series(0, {ROUTES - 1}) r;
INSERT INTO flights SELECT 1000 + r * 10 + s, 'ZZ ' || 1000 + r * 10 + s, 'A' || r, 'B' || r,
  now() + s * interval '6 hours', now() + s * interval '6 hours' + interval '2 hours', 7000,
  (ARRAY{SEATS})[s], 'scheduled'
  FROM generate_series(0, {ROUTES - 1}) r, generate_series(1, {len(SEATS)}) s;
INSERT INTO bookings SELECT 'BD' || n, 'p' || n, 1000 + (n % {ROUTES}) * 10,
  CASE WHEN n % 6 = 0 THEN 12000 ELSE 6000 END, 'confirmed'
  FROM generate_series(0, {ROUTES * PER_ROUTE - 1}) n;
"""
CANCEL = """
UPDATE flights SET status = 'cancelled' WHERE id >= 1000 AND id % 10 = 0;
UPDATE bookings SET status = 'cancelled' WHERE pnr LIKE 'BD%';
"""
progress = Counter()


async def passenger(client: httpx.AsyncClient, n: int):
    """One person. If the connection drops, they come back and look at where their chat stands."""
    headers, chat = None, f"big-day-{n}"
    while True:
        try:
            if headers is None:
                login = (await client.post(f"/login/p{n}")).raise_for_status().json()
                headers = {"Authorization": f"Bearer {login['token']}"}
            look = await client.get(f"/chats/{chat}", headers=headers)
            if look.status_code == 404:
                body = {"message": "My flight was cancelled, please help", "thread_id": chat}
                await client.post("/chat", json=body, headers=headers)
                continue
            state = look.raise_for_status().json()
            wait = state["wait"]
            if wait and wait["kind"] == "choice":
                flights = wait["flights"]
                pick = flights[0]["flight_id"] if flights and n % 5 else "refund"
                await client.post(f"/choices/{wait['id']}", json={"pick": pick}, headers=headers)
                continue
            if wait or state["status"] in ("done", "failed"):
                progress["manager" if wait else state["status"]] += 1
                return
        except httpx.HTTPError:
            progress["dropped connections"] += 1
        await asyncio.sleep(1)


async def main() -> int:
    pool = make_pool()
    await pool.open()

    async def sql(query):
        async with pool.connection() as conn:
            cursor = await conn.execute(query, prepare=False)
            return await cursor.fetchall() if cursor.description else []

    await sql(SETUP)
    await sql(CANCEL)
    start = time.perf_counter()
    limits = httpx.Limits(max_connections=400, max_keepalive_connections=0)
    async with httpx.AsyncClient(base_url=URL, timeout=90, limits=limits) as client:
        people = [asyncio.create_task(passenger(client, n)) for n in range(ROUTES * PER_ROUTE)]
        while not all(task.done() for task in people):
            await asyncio.sleep(2)
            print(f"{time.perf_counter() - start:5.0f}s {dict(progress)}", flush=True)
        await asyncio.gather(*people)
        took = time.perf_counter() - start

        login = (await client.post("/login/meera")).json()
        manager = {"Authorization": f"Bearer {login['token']}"}
        waiting = (await client.get("/approvals", headers=manager)).json()
        for item in waiting:
            await client.post(f"/approvals/{item['id']}", json={"approved": True}, headers=manager)

    [count] = await sql("""
      SELECT count(*) FILTER (WHERE status = 'confirmed') AS rebooked,
             count(*) FILTER (WHERE status = 'refunded') AS refunded,
             count(*) FILTER (WHERE status = 'cancelled') AS no_answer
      FROM bookings WHERE pnr LIKE 'BD%'""")
    [bad] = await sql(f"""
      SELECT (SELECT count(*) FROM (SELECT pnr FROM refunds GROUP BY pnr HAVING count(*) > 1) x)
               AS paid_twice,
             (SELECT count(*) FROM bookings b JOIN refunds r USING (pnr)
               WHERE b.status <> 'refunded') AS paid_and_flying,
             (SELECT count(*) FROM flights f WHERE id >= 1000 AND id % 10 > 0
               AND (ARRAY{SEATS})[id % 10] - seats_left <>
                   (SELECT count(*) FROM bookings b WHERE b.flight_id = f.id)) AS wrong_seat_counts
    """)
    [other] = await sql("""
      SELECT (SELECT count(*) FROM runs WHERE attempts > 1) AS picked_up_by_another_copy,
             (SELECT count(*) FROM checkpoint_writes WHERE blob IS NOT NULL
                AND position('was just taken'::bytea IN blob) > 0
                AND channel = 'messages') AS lost_the_race""")
    await pool.close()
    print(f"\n{ROUTES * PER_ROUTE} passengers in {took:.0f} seconds, {dict(progress)}")
    print(f"{len(waiting)} went to the manager\n{count}\n{other}\nmust all be zero: {bad}")
    return 0 if not any(bad.values()) and not count["no_answer"] else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
