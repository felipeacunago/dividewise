"""Who is calling?

* Web service (behind IAP): the user is the Google account IAP signed in. We verify the
  signed `x-goog-iap-jwt-assertion` header rather than trusting the plain email header.
* MCP service (public): the caller presents a DivideWise API token ("dw_...") created
  in the web app.
"""

import asyncio
import logging
import time

import jwt
from jwt import PyJWKClient

from . import service
from .config import settings
from .service import User

log = logging.getLogger(__name__)

IAP_JWKS_URL = "https://www.gstatic.com/iap/verify/public_key-jwk"
IAP_ISSUER = "https://cloud.google.com/iap"

_iap_jwks: PyJWKClient | None = None
# Short in-memory cache of IAP email -> user, so each page load does not hit the database.
_cache: dict[str, tuple[float, User]] = {}
_CACHE_TTL = 60.0


class AuthError(Exception):
    pass


def _cached(key: str) -> User | None:
    hit = _cache.get(key)
    return hit[1] if hit and hit[0] > time.monotonic() else None


def _remember(key: str, user: User) -> User:
    if len(_cache) > 1000:
        _cache.clear()
    _cache[key] = (time.monotonic() + _CACHE_TTL, user)
    return user


def forget_user(user_id: str) -> None:
    """Drop cached entries for a user (after a profile change or token revocation)."""
    for key in [k for k, (_, u) in _cache.items() if u.id == user_id]:
        _cache.pop(key, None)


def _verify_iap(assertion: str) -> dict:
    global _iap_jwks
    if _iap_jwks is None:
        _iap_jwks = PyJWKClient(IAP_JWKS_URL, cache_keys=True, lifespan=3600)
    key = _iap_jwks.get_signing_key_from_jwt(assertion)
    if not settings.iap_audience:
        raise AuthError("IAP_AUDIENCE is not configured")
    try:
        return jwt.decode(assertion, key.key, algorithms=["ES256"], audience=settings.iap_audience, issuer=IAP_ISSUER)
    except jwt.InvalidAudienceError:
        actual = jwt.decode(assertion, options={"verify_signature": False}).get("aud")
        log.error("IAP audience mismatch: expected %r, got %r", settings.iap_audience, actual)
        raise


async def user_from_iap(headers) -> User:
    assertion = headers.get("x-goog-iap-jwt-assertion")
    if assertion:
        try:
            claims = await asyncio.to_thread(_verify_iap, assertion)
        except AuthError:
            raise
        except Exception as exc:  # noqa: BLE001 - any failure means "not authenticated"
            raise AuthError(f"Invalid IAP assertion: {exc}") from exc
        email = (claims.get("email") or "").lower()
    elif settings.dev_user_email:
        email = settings.dev_user_email
    else:
        raise AuthError("Missing IAP identity")
    if not email:
        raise AuthError("IAP identity has no email")
    return _cached(f"email:{email}") or _remember(f"email:{email}", await service.user_for_email(email))


async def user_from_api_token(token: str | None) -> User:
    """Checked against the database on every request: revocation and expiry apply immediately."""
    if not token or not token.startswith(service.TOKEN_PREFIX):
        raise AuthError("Missing or malformed API token (send it as Authorization: Bearer dw_...)")
    user = await service.user_from_token(token)
    if user is None:
        raise AuthError("Invalid, revoked or expired API token")
    return user


def bearer(authorization: str | None) -> str | None:
    if not authorization:
        return None
    scheme, _, value = authorization.partition(" ")
    return value.strip() if scheme.lower() == "bearer" and value.strip() else None
