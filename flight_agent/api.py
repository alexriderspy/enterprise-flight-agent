import asyncio
import json
import logging
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

import jwt
from fastapi import Depends, FastAPI, HTTPException, Response
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from prometheus_client import CONTENT_TYPE_LATEST, Histogram, generate_latest
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from flight_agent.auth import SCOPES, sign, verify
from flight_agent.db import make_pool
from flight_agent.graph import build_graph
from flight_agent.runner import Busy, Runner

logging.basicConfig(level=logging.INFO)
SECONDS = Histogram("agent_run_seconds", "Time per run", buckets=(1, 2, 5, 10, 20, 40, 80))



@asynccontextmanager
async def lifespan(app: FastAPI):
    pool = make_pool()
    await pool.open()
    saver = AsyncPostgresSaver(pool)
    await saver.setup()
    app.state.runner = Runner(build_graph(saver), pool)
    recovery = asyncio.create_task(app.state.runner.recover())
    yield
    recovery.cancel()
    await pool.close()


app = FastAPI(title="Flight help", lifespan=lifespan)


class User(BaseModel):
    name: str
    scopes: list[str]


def current_user(
    credentials: HTTPAuthorizationCredentials = Depends(HTTPBearer()),
) -> User:
    try:
        claims = verify(credentials.credentials, "api")
    except jwt.PyJWTError:
        raise HTTPException(401, "Please log in again")
    return User(name=claims["sub"], scopes=claims["scope"].split())


def manager(user: User = Depends(current_user)) -> User:
    if "approve" not in user.scopes:
        raise HTTPException(403, "Only a manager can do this")
    return user


class Chat(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    thread_id: str | None = None


class Pick(BaseModel):
    pick: int | Literal["refund", "none"]


class Decision(BaseModel):
    approved: bool


@app.post("/login/{name}")
async def login(name: str) -> dict:
    """Stand-in for a real login. In production, tokens come from your identity provider."""
    rows = await app.state.runner.sql("SELECT role FROM people WHERE name = %s", name)
    if not rows:
        raise HTTPException(401, "Unknown user")
    role = rows[0]["role"]
    return {"token": sign(name, "api", SCOPES[role], minutes=60), "role": role}


@app.post("/chat")
async def chat(body: Chat, user: User = Depends(current_user)) -> StreamingResponse:
    thread_id = body.thread_id or uuid.uuid4().hex
    return stream(thread_id, user.name, body.message)


@app.get("/chats/{thread_id}")
async def chat_status(thread_id: str, user: User = Depends(current_user)) -> dict:
    found = await app.state.runner.look(thread_id, user.name)
    if found is None:
        raise HTTPException(404, "No such chat")
    return found


def stream(thread_id: str, owner: str, message: str | None) -> StreamingResponse:
    async def events():
        yield line({"type": "thread", "thread_id": thread_id})
        try:
            with SECONDS.time():
                async for event in app.state.runner.stream(thread_id, owner, message):
                    yield line(event)
        except Busy:
            yield line({"type": "error", "text": "This chat is busy or waiting for an answer"})

    return StreamingResponse(events(), media_type="text/event-stream")


def line(event: dict) -> str:
    return f"data: {json.dumps(event)}\n\n"


@app.post("/choices/{wait_id}")
async def choose(wait_id: str, body: Pick, user: User = Depends(current_user)):
    rows = await app.state.runner.sql(
        """
        UPDATE waits SET answer = %s, answered_by = %s
        WHERE id = %s AND kind = 'choice' AND answer IS NULL AND owner = %s
          AND (%s IN ('refund', 'none')
               OR question->'flights' @> jsonb_build_array(jsonb_build_object('flight_id', %s)))
        RETURNING thread_id, owner
        """,
        Jsonb({"pick": body.pick}), user.name, wait_id, user.name, str(body.pick),
        body.pick if isinstance(body.pick, int) else -1,
    )
    return resume(rows)


@app.get("/approvals")
async def approvals(user: User = Depends(manager)) -> list[dict]:
    return await app.state.runner.sql(
        "SELECT id, owner, question FROM waits "
        "WHERE kind = 'approval' AND answer IS NULL ORDER BY created_at"
    )


@app.post("/approvals/{wait_id}")
async def decide(wait_id: str, body: Decision, user: User = Depends(manager)):
    rows = await app.state.runner.sql(
        """
        UPDATE waits SET answer = %s, answered_by = %s
        WHERE id = %s AND kind = 'approval' AND answer IS NULL AND owner <> %s
        RETURNING thread_id, owner
        """,
        Jsonb({"approved": body.approved, "by": user.name}), user.name, wait_id, user.name,
    )
    return resume(rows)


def resume(rows: list[dict]) -> StreamingResponse:
    if not rows:
        raise HTTPException(409, "Already answered, or not yours to answer")
    return stream(rows[0]["thread_id"], rows[0]["owner"], None)


@app.get("/metrics")
async def metrics() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/health")
async def health() -> dict:
    await app.state.runner.sql("SELECT 1")
    return {"ok": True}


@app.get("/")
async def home() -> FileResponse:
    return FileResponse(Path(__file__).parent.parent / "web" / "index.html")
