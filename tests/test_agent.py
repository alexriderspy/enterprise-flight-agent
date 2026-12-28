import asyncio
import os
import subprocess
import sys

import httpx
import pytest
from langchain_core.messages import AIMessage
from langchain_mcp_adapters.client import MultiServerMCPClient
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.types.json import Jsonb

from flight_agent import graph as graph_module
from flight_agent.auth import sign
from flight_agent.graph import build_graph
from flight_agent.runner import Busy, Runner
from flight_agent.scripted import ScriptedModel, ask
from flight_agent.tools import connect, do_action, read_tools
from tests.conftest import wait_for


async def play(runner, thread, owner, message=None):
    return [event async for event in runner.stream(thread, owner, message)]


async def answer(runner, thread, owner, reply):
    await runner.sql(
        "UPDATE waits SET answer = %s WHERE thread_id = %s AND answer IS NULL", Jsonb(reply), thread
    )
    return await play(runner, thread, owner)


async def one(runner, query, *args):
    return (await runner.sql(query, *args))[0]


async def test_rebook_takes_one_seat(runner):
    events = await play(runner, "t", "ananya", "help")
    offer = next(e for e in events if e["type"] == "wait")
    assert [f["flight_id"] for f in offer["flights"]] == [101, 102, 103]
    assert (await answer(runner, "t", "ananya", {"pick": 102}))[-1]["status"] == "done"
    booking = await one(runner, "SELECT flight_id, status FROM bookings WHERE pnr = 'QK7M2A'")
    assert booking == {"flight_id": 102, "status": "confirmed"}
    assert (await one(runner, "SELECT seats_left FROM flights WHERE id = 102"))["seats_left"] == 11


async def test_small_refund_needs_no_manager(runner):
    await play(runner, "t", "ananya", "help")
    await answer(runner, "t", "ananya", {"pick": "refund"})
    refund = await one(runner, "SELECT amount, asked_by, approved_by FROM refunds")
    assert refund == {"amount": 6200, "asked_by": "ananya", "approved_by": "rules"}


@pytest.mark.parametrize("approved", [True, False])
async def test_big_refund_waits_for_a_manager(runner, approved):
    await play(runner, "t", "rahul", "help")
    events = await answer(runner, "t", "rahul", {"pick": "refund"})
    assert next(e for e in events if e["type"] == "wait")["kind"] == "approval"
    assert await runner.sql("SELECT * FROM refunds") == []
    with pytest.raises(Busy):
        await play(runner, "t", "rahul", "hurry up")
    await answer(runner, "t", "rahul", {"approved": approved, "by": "meera"})
    paid = await runner.sql("SELECT amount, approved_by FROM refunds")
    assert paid == ([{"amount": 14800, "approved_by": "meera"}] if approved else [])


class Lying(ScriptedModel):
    call: dict

    def next_step(self, messages) -> AIMessage:
        return ask("offer_choices", **self.call) if len(messages) == 2 else AIMessage("Sorry.")


@pytest.mark.parametrize("owner, call, expected", [
    ("ananya", {"pnr": "TR4N8C", "flight_ids": [101]}, "no booking with that PNR"),
    ("farah", {"pnr": "WX9P3D", "flight_ids": []}, "not cancelled"),
])
async def test_wrong_offers_are_refused(runner, monkeypatch, owner, call, expected):
    monkeypatch.setattr(graph_module, "make_model", lambda: Lying(call=call))
    assert expected in str(await play(runner, "t", owner, "help"))


async def test_invented_flights_disappear(runner, monkeypatch):
    call = {"pnr": "QK7M2A", "flight_ids": [999, 300, 102]}
    monkeypatch.setattr(graph_module, "make_model", lambda: Lying(call=call))
    events = await play(runner, "t", "ananya", "help")
    offer = next(e for e in events if e["type"] == "wait")
    assert [f["flight_id"] for f in offer["flights"]] == [102]


async def test_model_only_gets_reading_tools(runner):
    names = {t.name for t in await read_tools("ananya")}
    assert names == {"my_bookings", "search_flights", "search_rules"}


async def test_same_key_pays_once(runner):
    action = {"type": "refund", "pnr": "QK7M2A"}
    results = await asyncio.gather(
        *(do_action("ananya", "rules", action, "same") for _ in range(5))
    )
    assert sorted(r["repeated"] for r in results) == [False, True, True, True, True]
    assert (await one(runner, "SELECT count(*) FROM refunds"))["count"] == 1


async def test_two_people_one_seat(runner):
    await runner.sql("UPDATE bookings SET flight_id = 100 WHERE passenger = 'dev'")
    results = await asyncio.gather(
        do_action("ananya", "rules", {"type": "rebook", "pnr": "QK7M2A", "flight_id": 101}, "a"),
        do_action("dev", "rules", {"type": "rebook", "pnr": "HB2L6E", "flight_id": 101}, "b"),
    )
    assert sorted(r["ok"] for r in results) == [False, True]
    assert (await one(runner, "SELECT seats_left FROM flights WHERE id = 101"))["seats_left"] == 0


async def call_with(server, token, tool, args):
    client = MultiServerMCPClient({server: connect(server, token)})
    tools = {t.name: t for t in await client.get_tools()}
    return str(await tools[tool].ainvoke(args))


async def test_flights_token_is_useless_at_payments(runner):
    token = sign("ananya", "flights", ["flights:read", "refunds:write"])
    with pytest.raises(BaseException) as error:
        await call_with("payments", token, "refund", {"pnr": "QK7M2A", "idempotency_key": "k"})
    assert "401" in repr(error.value) or "401" in repr(getattr(error.value, "exceptions", ""))


async def test_token_is_only_good_for_its_own_action(runner):
    token = sign("ananya", "payments", ["refunds:write"], approved_by="rules",
                 action={"type": "refund", "pnr": "QK7M2A"})
    args = {"pnr": "TR4N8C", "idempotency_key": "k"}
    try:
        text = await call_with("payments", token, "refund", args)
    except Exception as error:
        text = str(error)
    assert "not signed for this refund" in text
    assert await runner.sql("SELECT * FROM refunds") == []


async def test_message_survives_a_crash_before_the_first_save(runner):
    await runner.claim("t", "ananya", "help")
    await runner.sql("UPDATE runs SET lease_until = now() - interval '1 second'")
    events = await play(runner, "t", "ananya")
    assert events[-1]["status"] == "waiting"


async def test_continuing_never_creates_a_chat(runner):
    with pytest.raises(Busy):
        await play(runner, "gone", "ananya")
    assert await runner.sql("SELECT * FROM runs") == []


@pytest.mark.parametrize("step", range(7))
async def test_no_step_can_strand_a_passenger(runner, pool, step):
    """Break the save after every step in turn. The chat must still reach the cards."""

    class Breaking(AsyncPostgresSaver):
        broken = False

        async def aput(self, config, checkpoint, metadata, new_versions):
            if metadata["step"] == step and not self.broken:
                self.broken = True
                raise ConnectionError("the database went away")
            return await super().aput(config, checkpoint, metadata, new_versions)

    saver = Breaking(pool)
    runner = Runner(build_graph(saver), pool)
    assert (await play(runner, "t", "ananya", "help"))[-1]["status"] == "retrying"
    assert saver.broken
    await runner.sql("UPDATE runs SET lease_until = now() - interval '1 second'")
    assert (await play(runner, "t", "ananya"))[-1]["status"] == "waiting"


async def test_server_dies_right_after_paying(runner):
    """The real thing: a real process, killed after the refund and before it is written down."""

    def start(port, **extra):
        env = {**os.environ, "MODEL": "scripted", "LEASE_SECONDS": "3", **extra}
        command = [sys.executable, "-m", "uvicorn", "flight_agent.api:app", "--port", str(port)]
        process = subprocess.Popen(command, env=env)
        wait_for(port)
        return process

    first = start(8101, CRASH_AFTER_PAYMENT="true")
    second = None
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            login = (await client.post("http://localhost:8101/login/ananya")).json()
            client.headers["Authorization"] = f"Bearer {login['token']}"
            body = {"message": "help", "thread_id": "crash"}
            await client.post("http://localhost:8101/chat", json=body)
            wait = await one(runner, "SELECT id FROM waits")
            with pytest.raises(httpx.HTTPError):
                await client.post(f"http://localhost:8101/choices/{wait['id']}",
                                  json={"pick": "refund"})
            assert first.wait(timeout=5) == 1
            assert (await one(runner, "SELECT status FROM runs"))["status"] == "running"

            second = start(8102)
            for _ in range(60):
                chat = (await client.get("http://localhost:8102/chats/crash")).json()
                if chat["status"] == "done":
                    break
                await asyncio.sleep(0.5)
        assert "Refunded 6200" in chat["messages"][-1]["text"]
        assert (await one(runner, "SELECT count(*) FROM refunds"))["count"] == 1
        assert (await one(runner, "SELECT attempts FROM runs"))["attempts"] == 2
    finally:
        first.kill()
        if second:
            second.terminate()


async def test_departed_flight_is_not_booked(runner):
    await runner.sql("UPDATE flights SET departs_at = now() - interval '1 hour' WHERE id = 102")
    action = {"type": "rebook", "pnr": "QK7M2A", "flight_id": 102}
    result = await do_action("ananya", "rules", action, "late")
    assert result["ok"] is False
    assert (await one(runner, "SELECT seats_left FROM flights WHERE id = 102"))["seats_left"] == 12
    booking = await one(runner, "SELECT flight_id, status FROM bookings WHERE pnr = 'QK7M2A'")
    assert booking == {"flight_id": 100, "status": "cancelled"}
