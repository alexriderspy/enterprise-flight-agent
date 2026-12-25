"""What all four MCP servers share: a database pool, a health check and token checking."""
from contextlib import asynccontextmanager

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.settings import AuthSettings
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from starlette.responses import JSONResponse

from flight_agent.auth import ISSUER, UserToken, Verifier
from flight_agent.db import make_pool

pool = make_pool()


@asynccontextmanager
async def lifespan(_server):
    if pool.closed:
        await pool.open()
    yield {}


def make_server(name: str, port: int, scope: str) -> FastMCP:
    server = FastMCP(
        name,
        host="0.0.0.0",
        port=port,
        lifespan=lifespan,
        stateless_http=True,
        json_response=True,
        token_verifier=Verifier(audience=name),
        auth=AuthSettings(
            issuer_url=ISSUER,
            resource_server_url=f"http://{name}:{port}/mcp",
            required_scopes=[scope],
        ),
        transport_security=TransportSecuritySettings(
            allowed_hosts=[f"{name}:{port}", f"localhost:{port}"],
        ),
    )

    @server.custom_route("/health", methods=["GET"])
    async def health(_request):
        return JSONResponse({"ok": True})

    return server


def caller() -> UserToken:
    return get_access_token()
