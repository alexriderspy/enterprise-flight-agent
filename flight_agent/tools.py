"""The agent's side of MCP. Every server gets its own short token, for this passenger only."""
import json
import ssl

import httpx
from langchain_core.tools import BaseTool, tool
from langchain_mcp_adapters.client import MultiServerMCPClient

from flight_agent.auth import sign
from flight_agent.settings import settings

URLS = {
    "flights": settings.flights_url,
    "bookings": settings.bookings_url,
    "rules": settings.rules_url,
    "payments": settings.payments_url,
}


TLS = ssl.create_default_context()  # slow to build, so every connection shares one


def http_client(headers=None, timeout=None, auth=None) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        headers=headers, timeout=timeout or 30, auth=auth, verify=TLS, follow_redirects=True
    )


def connect(server: str, token: str) -> dict:
    return {
        "transport": "streamable_http",
        "url": URLS[server],
        "headers": {"Authorization": f"Bearer {token}"},
        "httpx_client_factory": http_client,
    }


async def read_tools(passenger: str) -> list[BaseTool]:
    """What the model may use on its own: it can look, and it can't change anything."""
    client = MultiServerMCPClient({
        name: connect(name, sign(passenger, name, [f"{name}:read"]))
        for name in ("flights", "bookings", "rules")
    })
    return [t for t in await client.get_tools() if t.name != "rebook"]


async def do_action(passenger: str, approved_by: str, action: dict, key: str) -> dict:
    """Sign a one-minute token for exactly this action, then ask the right server to do it."""
    server, scopes = {
        "rebook": ("bookings", ["bookings:read", "bookings:write"]),
        "refund": ("payments", ["refunds:write"]),
    }[action["type"]]
    token = sign(passenger, server, scopes, minutes=1, action=action, approved_by=approved_by)
    client = MultiServerMCPClient({server: connect(server, token)})
    tools = {t.name: t for t in await client.get_tools()}
    details = {name: value for name, value in action.items() if name != "type"}
    result = await tools[action["type"]].ainvoke({**details, "idempotency_key": key})
    return read_json(result)[0]


def read_json(blocks) -> list[dict]:
    """MCP answers in blocks of text. Each block here holds one JSON object."""
    if not blocks:
        return []
    if isinstance(blocks, str):
        raise RuntimeError(blocks)
    return [json.loads(block["text"]) for block in blocks]


@tool
def offer_choices(pnr: str, flight_ids: list[int]) -> str:
    """Show the passenger up to three flights to pick from. A full refund is always added.
    This changes nothing. The passenger makes the choice."""
    raise NotImplementedError("The graph handles this call")
