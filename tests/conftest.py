"""Starts the four real MCP servers against the real Postgres. Only the model is scripted."""
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

from flight_agent.db import make_pool
from flight_agent.graph import build_graph
from flight_agent.runner import Runner
from flight_agent.settings import settings

SEED = (Path(__file__).parent.parent / "db" / "seed.sql").read_text()


def wait_for(port: int):
    for _ in range(120):
        try:
            return httpx.get(f"http://localhost:{port}/health").raise_for_status()
        except httpx.HTTPError:
            time.sleep(0.25)
    raise RuntimeError(f"nothing healthy on port {port}")


@pytest.fixture(scope="session", autouse=True)
def servers():
    ports = {"flights": 9001, "bookings": 9002, "rules": 9003, "payments": 9004}
    running = [
        subprocess.Popen([sys.executable, "-m", f"flight_agent.servers.{name}"]) for name in ports
    ]
    for port in ports.values():
        wait_for(port)
    yield
    for process in running:
        process.terminate()


@pytest.fixture(scope="session")
async def pool():
    pool = make_pool()
    await pool.open()
    await AsyncPostgresSaver(pool).setup()
    yield pool
    await pool.close()


@pytest.fixture
async def runner(pool, monkeypatch):
    monkeypatch.setattr(settings, "model", "scripted")
    async with pool.connection() as conn:
        await conn.execute(
            "TRUNCATE people, flights, bookings, refunds, rules, runs, waits, "
            "checkpoints, checkpoint_blobs, checkpoint_writes CASCADE"
        )
        await conn.execute(SEED, prepare=False)
    return Runner(build_graph(AsyncPostgresSaver(pool)), pool)
