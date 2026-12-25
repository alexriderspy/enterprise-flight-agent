"""Runs the graph, one worker per conversation, and picks up runs that a dead worker left behind."""
import asyncio
import logging
import uuid
from contextlib import asynccontextmanager

from langchain_core.messages import HumanMessage, ToolMessage
from langgraph.types import Command
from prometheus_client import Counter
from psycopg.types.json import Jsonb

from flight_agent.graph import Context
from flight_agent.settings import settings
from flight_agent.tools import read_json

log = logging.getLogger("runner")
RUNS = Counter("agent_runs_total", "Runs by how they ended", ["status"])


class Busy(Exception):
    pass


class Runner:
    def __init__(self, graph, pool):
        self.graph = graph
        self.pool = pool
        self.tasks = set()
        self.room = asyncio.Semaphore(settings.max_runs)

    async def sql(self, query: str, *args) -> list[dict]:
        async with self.pool.connection() as conn:
            cursor = await conn.execute(query, args)
            return await cursor.fetchall() if cursor.description else []

    async def claim(self, thread_id: str, owner: str, message: str | None) -> bool:
        """Take the conversation, so that no other copy of the app works on it."""
        if message is not None:
            rows = await self.sql(
                """
                INSERT INTO runs (thread_id, owner, message, message_id, status, lease_until)
                VALUES (%s, %s, %s, %s, 'running', now() + make_interval(secs => %s))
                ON CONFLICT (thread_id) DO UPDATE
                  SET message = EXCLUDED.message, message_id = EXCLUDED.message_id,
                      status = 'running', attempts = 1, lease_until = EXCLUDED.lease_until
                  WHERE runs.owner = EXCLUDED.owner AND runs.status = 'done'
                RETURNING thread_id
                """,
                thread_id, owner, message, uuid.uuid4().hex, settings.lease_seconds,
            )
        else:
            rows = await self.sql(
                """
                UPDATE runs
                SET attempts = CASE WHEN status = 'running' THEN attempts + 1 ELSE 1 END,
                    status = 'running', lease_until = now() + make_interval(secs => %s)
                WHERE thread_id = %s AND owner = %s
                  AND (status = 'waiting' OR (status = 'running' AND lease_until < now()))
                RETURNING thread_id
                """,
                settings.lease_seconds, thread_id, owner,
            )
        return bool(rows)

    @asynccontextmanager
    async def heartbeat(self, thread_id: str):
        async def beat():
            while True:
                await asyncio.sleep(settings.lease_seconds / 4)
                await self.sql(
                    "UPDATE runs SET lease_until = now() + make_interval(secs => %s) "
                    "WHERE thread_id = %s",
                    settings.lease_seconds, thread_id,
                )

        task = asyncio.create_task(beat())
        try:
            yield
        finally:
            task.cancel()

    async def stream(self, thread_id: str, owner: str, message: str | None = None):
        """Start the run on its own and yield its events. If the reader leaves, the run goes on."""
        if not await self.claim(thread_id, owner, message):
            raise Busy(thread_id)
        events = asyncio.Queue()
        task = asyncio.create_task(self.work(thread_id, owner, events))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        while (event := await events.get()) is not None:
            yield event

    async def work(self, thread_id: str, owner: str, events: asyncio.Queue):
        config = {"configurable": {"thread_id": thread_id}, "recursion_limit": 25}
        try:
            async with self.heartbeat(thread_id), self.room:
                more, step = await self.next_input(thread_id, config)
                if more:
                    async for update in self.graph.astream(
                        step, config, context=Context(passenger=owner),
                        stream_mode="updates", durability="sync",
                    ):
                        for event in to_events(update):
                            events.put_nowait(event)
                wait = await self.finish(thread_id, owner, config)
            status = "waiting" if wait else "done"
        except Exception:
            log.exception("run %s stopped", thread_id)
            status = await self.give_up_or_retry(thread_id)
        else:
            await self.sql("UPDATE runs SET status = %s WHERE thread_id = %s", status, thread_id)
        RUNS.labels(status).inc()
        if status == "waiting":
            events.put_nowait({"type": "wait", **wait})
        events.put_nowait({"type": "status", "status": status})
        events.put_nowait(None)

    async def give_up_or_retry(self, thread_id: str) -> str:
        """Leave the run as 'running' so recovery tries again, up to three times."""
        rows = await self.sql(
            "UPDATE runs SET status = CASE WHEN attempts >= 3 THEN 'failed' ELSE status END "
            "WHERE thread_id = %s RETURNING status",
            thread_id,
        )
        return "failed" if rows[0]["status"] == "failed" else "retrying"

    async def next_input(self, thread_id: str, config: dict) -> tuple[bool, object]:
        """Work out where this conversation stopped. Returns (is there work, what to feed in)."""
        run = (await self.sql("SELECT * FROM runs WHERE thread_id = %s", thread_id))[0]
        state = await self.graph.aget_state(config)
        if state.interrupts:
            rows = await self.sql("SELECT answer FROM waits WHERE id = %s", state.interrupts[0].id)
            if not rows or rows[0]["answer"] is None:
                return False, None
            return True, Command(resume=rows[0]["answer"])
        seen = {message.id for message in state.values.get("messages", [])}
        if run["message_id"] not in seen:
            return True, {"messages": [HumanMessage(run["message"], id=run["message_id"])]}
        # state.next is empty when a step finished but the next one was never written down.
        # The last saved checkpoint still knows there is more to do.
        async for saved in self.graph.aget_state_history(config, limit=1):
            return bool(saved.next), None

    async def look(self, thread_id: str, owner: str) -> dict | None:
        """Where a conversation stands, for a passenger who comes back to it."""
        runs = await self.sql(
            "SELECT status FROM runs WHERE thread_id = %s AND owner = %s", thread_id, owner
        )
        if not runs:
            return None
        waits = await self.sql(
            "SELECT id, question FROM waits WHERE thread_id = %s AND answer IS NULL", thread_id
        )
        state = await self.graph.aget_state({"configurable": {"thread_id": thread_id}})
        said = [
            {"who": message.type, "text": message.text}
            for message in state.values.get("messages", [])
            if message.type in ("human", "ai") and message.text
        ]
        wait = {"id": waits[0]["id"], **waits[0]["question"]} if waits else None
        return {"status": runs[0]["status"], "messages": said, "wait": wait}

    async def finish(self, thread_id: str, owner: str, config: dict) -> dict | None:
        """If the graph stopped to wait for a person, write down what it is waiting for."""
        state = await self.graph.aget_state(config)
        if not state.interrupts:
            return None
        waiting = state.interrupts[0]
        await self.sql(
            "INSERT INTO waits (id, thread_id, owner, kind, question) VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT DO NOTHING",
            waiting.id, thread_id, owner, waiting.value["kind"], Jsonb(waiting.value),
        )
        return {"id": waiting.id, **waiting.value}

    async def recover(self):
        """Every few seconds, finish runs whose worker stopped renewing its lease."""
        while True:
            lost = await self.sql(
                "SELECT thread_id, owner FROM runs WHERE status = 'running' AND lease_until < now()"
            )
            for row in lost:
                try:
                    log.warning("picking up %s", row["thread_id"])
                    async for _ in self.stream(row["thread_id"], row["owner"]):
                        pass
                except Busy:
                    pass
                except Exception:
                    log.exception("could not recover %s", row["thread_id"])
            await asyncio.sleep(5)


def to_events(update: dict):
    """Turn one finished step of the graph into lines for the web page."""
    for node, change in update.items():
        if not isinstance(change, dict):
            continue
        for message in change.get("messages", []):
            if message.name == "search_rules" and isinstance(message.content, list):
                yield {"type": "rules", "rules": read_json(message.content)}
                continue
            if isinstance(message, ToolMessage):
                yield {"type": "result", "node": node, "text": str(message.content)[:400]}
                continue
            if message.text:
                yield {"type": "text", "text": message.text}
            for call in message.tool_calls:
                yield {"type": "tool", "name": call["name"], "args": call["args"]}
