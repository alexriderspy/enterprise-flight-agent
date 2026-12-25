"""Tokens. The API signs them with the private key; MCP servers only hold the public key."""
import time
from functools import lru_cache
from pathlib import Path

import jwt
from cryptography.hazmat.primitives.serialization import (
    load_pem_private_key,
    load_pem_public_key,
)
from mcp.server.auth.provider import AccessToken, TokenVerifier

from flight_agent.settings import settings

ISSUER = "http://flight-api"

SCOPES = {"passenger": ["chat"], "manager": ["approve"]}


# Reading a key from disk is slow, so each one is loaded once and kept.
@lru_cache
def private_key():
    return load_pem_private_key(Path(settings.private_key_path).read_bytes(), password=None)


@lru_cache
def public_key():
    return load_pem_public_key(Path(settings.public_key_path).read_bytes())


def sign(user: str, audience: str, scopes: list[str], minutes: int = 5, **claims) -> str:
    now = int(time.time())
    payload = {
        "iss": ISSUER,
        "sub": user,
        "aud": audience,
        "scope": " ".join(scopes),
        "iat": now,
        "exp": now + minutes * 60,
        **claims,
    }
    return jwt.encode(payload, private_key(), algorithm="RS256")


def verify(token: str, audience: str) -> dict:
    return jwt.decode(
        token,
        public_key(),
        algorithms=["RS256"],
        audience=audience,
        issuer=ISSUER,
    )


class UserToken(AccessToken):
    claims: dict


class Verifier(TokenVerifier):
    """Runs inside every MCP server, on every request."""

    def __init__(self, audience: str):
        self.audience = audience

    async def verify_token(self, token: str) -> UserToken | None:
        try:
            claims = verify(token, self.audience)
        except jwt.PyJWTError:
            return None
        return UserToken(
            token=token,
            client_id=claims["sub"],
            scopes=claims["scope"].split(),
            expires_at=claims["exp"],
            claims=claims,
        )
