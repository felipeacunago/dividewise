"""Resolve a bearer credential to a User.

Two kinds of credentials are accepted:
  * Supabase access tokens (JWTs signed with the project's asymmetric keys, verified via JWKS)
  * DivideWise API tokens ("dw_..."), created in the app and used by MCP clients
"""

import asyncio
import time

import jwt
from jwt import PyJWKClient

from . import service
from .config import settings
from .service import User

_jwks_client: PyJWKClient | None = None

# Small in-memory cache so an MCP request is not looked up twice (wrapper + tool).
_token_cache: dict[str, tuple[float, User]] = {}
_TOKEN_CACHE_TTL = 60.0


class AuthError(Exception):
    pass


def _verify_jwt(token: str) -> dict:
    global _jwks_client
    if _jwks_client is None:
        _jwks_client = PyJWKClient(settings.supabase_jwks_url, cache_keys=True, lifespan=3600)
    signing_key = _jwks_client.get_signing_key_from_jwt(token)
    return jwt.decode(
        token,
        signing_key.key,
        algorithms=["ES256", "RS256", "EdDSA"],
        audience="authenticated",
        issuer=f"{settings.supabase_url}/auth/v1",
    )


async def user_from_jwt(token: str) -> User:
    try:
        claims = await asyncio.to_thread(_verify_jwt, token)
    except Exception as exc:  # noqa: BLE001 - any failure means "not authenticated"
        raise AuthError(f"Invalid session: {exc}") from exc
    email = claims.get("email")
    meta = claims.get("user_metadata") or {}
    name = meta.get("display_name") or meta.get("full_name") or meta.get("name") or (email or "").split("@")[0]
    return User(id=claims["sub"], email=email, name=name or "Usuario")


async def user_from_api_token(token: str) -> User:
    now = time.monotonic()
    cached = _token_cache.get(token)
    if cached and cached[0] > now:
        return cached[1]
    user = await service.user_from_token(token)
    if user is None:
        raise AuthError("Invalid API token")
    _token_cache[token] = (now + _TOKEN_CACHE_TTL, user)
    if len(_token_cache) > 1000:
        _token_cache.clear()
    return user


async def resolve(credential: str | None) -> User:
    if not credential:
        raise AuthError("Missing credentials")
    if credential.startswith(service.TOKEN_PREFIX):
        return await user_from_api_token(credential)
    return await user_from_jwt(credential)


def bearer(authorization: str | None) -> str | None:
    if not authorization:
        return None
    scheme, _, value = authorization.partition(" ")
    return value.strip() if scheme.lower() == "bearer" and value.strip() else None
