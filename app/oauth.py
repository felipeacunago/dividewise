"""OAuth 2.1 authorization server for MCP clients.

Flow (what Claude does when you add the connector):
  1. Calls /mcp without a token -> 401 pointing at /.well-known/oauth-protected-resource/mcp.
  2. Discovers this server's metadata and registers itself at /register (dynamic client registration).
  3. Opens /authorize in the browser. `authorize()` below stores the request and redirects to the
     consent page on the web service, which sits behind IAP, so the person is identified by their
     Google account without a separate login.
  4. On "Permitir", the web service creates a one-time code and redirects back to the client.
  5. The client exchanges the code (with PKCE) at /token for a 1-hour access token and a 30-day
     refresh token; every refresh rotates both, so an active connection stays signed in.

The SDK implements the HTTP endpoints; this module is the storage behind them. Codes and tokens
are random 256-bit values stored only as SHA-256 hashes. Static "dw_" API tokens remain valid too.
"""

import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    RefreshToken,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

from . import service
from .config import settings
from .db import DBError, db
from .service import ServiceError, User, hash_token

SCOPE = "dividewise"
ACCESS_TOKEN_TTL = timedelta(hours=1)
REFRESH_TOKEN_TTL = timedelta(days=30)
CODE_TTL = timedelta(minutes=5)
REQUEST_TTL = timedelta(minutes=10)
API_TOKEN_CLIENT_ID = "dividewise-api-token"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.isoformat()


def _not_expired() -> str:
    return f'gt."{_iso(_now())}"'


def _epoch(value: str) -> int:
    return int(datetime.fromisoformat(value).timestamp())


class DivideWiseOAuthProvider:
    # ------------------------------------------------------------ clients

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        row = await db.select_one("oauth_clients", {"client_id": f"eq.{client_id}"})
        return OAuthClientInformationFull.model_validate(row["info"]) if row else None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        if not client_info.redirect_uris:
            raise RegistrationError("invalid_redirect_uri", "At least one redirect_uri is required")
        await db.insert(
            "oauth_clients",
            {"client_id": client_info.client_id, "info": client_info.model_dump(mode="json", exclude_none=True)},
        )

    # ------------------------------------------------------------ authorization

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        if not settings.web_public_url:
            raise AuthorizeError("server_error", "WEB_PUBLIC_URL is not configured")
        request_id = secrets.token_urlsafe(32)
        await db.insert(
            "oauth_requests",
            {
                "id": request_id,
                "client_id": client.client_id,
                "params": params.model_dump(mode="json"),
                "expires_at": _iso(_now() + REQUEST_TTL),
            },
        )
        return f"{settings.web_public_url}/oauth/consent?request={request_id}"

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        row = await db.select_one(
            "oauth_codes",
            {
                "code_hash": f"eq.{hash_token(authorization_code)}",
                "client_id": f"eq.{client.client_id}",
                "expires_at": _not_expired(),
            },
        )
        if row is None:
            return None
        p = row["params"]
        return AuthorizationCode(
            code=authorization_code,
            scopes=p.get("scopes") or [SCOPE],
            expires_at=_epoch(row["expires_at"]),
            client_id=row["client_id"],
            code_challenge=p["code_challenge"],
            redirect_uri=p["redirect_uri"],
            redirect_uri_provided_explicitly=p["redirect_uri_provided_explicitly"],
            resource=p.get("resource"),
            subject=row["user_id"],
        )

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        # Delete first: a code works exactly once, even under concurrent requests.
        used = await db.delete("oauth_codes", {"code_hash": f"eq.{hash_token(authorization_code.code)}"})
        if not used:
            raise TokenError("invalid_grant", "Authorization code already used")
        return await self._issue(
            client.client_id, authorization_code.subject, authorization_code.scopes, authorization_code.resource
        )

    # ------------------------------------------------------------ tokens

    async def _issue(self, client_id: str, user_id: str | None, scopes: list[str], resource: str | None) -> OAuthToken:
        if not user_id:
            raise TokenError("invalid_grant", "Grant has no user")
        now = _now()
        access, refresh = "dwa_" + secrets.token_urlsafe(32), "dwr_" + secrets.token_urlsafe(32)
        common = {"client_id": client_id, "user_id": user_id, "scopes": scopes, "resource": resource}
        await db.insert(
            "oauth_tokens",
            [
                {**common, "token_hash": hash_token(access), "kind": "access", "expires_at": _iso(now + ACCESS_TOKEN_TTL)},
                {**common, "token_hash": hash_token(refresh), "kind": "refresh", "expires_at": _iso(now + REFRESH_TOKEN_TTL)},
            ],
        )
        try:  # housekeeping: drop this user's expired tokens
            await db.delete("oauth_tokens", {"user_id": f"eq.{user_id}", "expires_at": f'lt."{_iso(now)}"'})
        except DBError:
            pass
        return OAuthToken(
            access_token=access,
            expires_in=int(ACCESS_TOKEN_TTL.total_seconds()),
            scope=" ".join(scopes),
            refresh_token=refresh,
        )

    async def _load_token(self, token: str, kind: str, client_id: str | None = None) -> dict[str, Any] | None:
        filters = {"token_hash": f"eq.{hash_token(token)}", "kind": f"eq.{kind}", "expires_at": _not_expired()}
        if client_id:
            filters["client_id"] = f"eq.{client_id}"
        return await db.select_one("oauth_tokens", filters)

    async def load_refresh_token(self, client: OAuthClientInformationFull, refresh_token: str) -> RefreshToken | None:
        row = await self._load_token(refresh_token, "refresh", client.client_id)
        if row is None:
            return None
        return RefreshToken(
            token=refresh_token,
            client_id=row["client_id"],
            scopes=row["scopes"],
            expires_at=_epoch(row["expires_at"]),
            resource=row.get("resource"),
            subject=row["user_id"],
        )

    async def exchange_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: RefreshToken, scopes: list[str]
    ) -> OAuthToken:
        used = await db.delete("oauth_tokens", {"token_hash": f"eq.{hash_token(refresh_token.token)}"})
        if not used:
            raise TokenError("invalid_grant", "Refresh token already used")
        if scopes and not set(scopes) <= set(refresh_token.scopes):
            raise TokenError("invalid_scope", "Cannot widen scopes on refresh")
        return await self._issue(client.client_id, refresh_token.subject, scopes or refresh_token.scopes, refresh_token.resource)

    async def load_access_token(self, token: str) -> AccessToken | None:
        if token.startswith(service.TOKEN_PREFIX):  # static API token created in Ajustes
            user = await service.user_from_token(token)
            if user is None:
                return None
            return AccessToken(token=token, client_id=API_TOKEN_CLIENT_ID, scopes=[SCOPE], subject=user.id)
        row = await self._load_token(token, "access")
        if row is None:
            return None
        return AccessToken(
            token=token,
            client_id=row["client_id"],
            scopes=row["scopes"],
            expires_at=_epoch(row["expires_at"]),
            resource=row.get("resource"),
            subject=row["user_id"],
        )

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        if token.client_id == API_TOKEN_CLIENT_ID:
            return  # static tokens are revoked from the web app
        if isinstance(token, RefreshToken) and token.subject:
            # Revoking the refresh token ends the whole connection for that client.
            await db.delete("oauth_tokens", {"user_id": f"eq.{token.subject}", "client_id": f"eq.{token.client_id}"})
        else:
            await db.delete("oauth_tokens", {"token_hash": f"eq.{hash_token(token.token)}"})


provider = DivideWiseOAuthProvider()


# ---------------------------------------------------------------- consent (web service, behind IAP)


async def load_consent_request(request_id: str, user: User) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return (request row, client info) and bind the request to this user with a fresh CSRF token."""
    row = await db.select_one("oauth_requests", {"id": f"eq.{request_id}", "expires_at": _not_expired()})
    if row is None:
        raise ServiceError("Authorization request not found or expired")
    if row.get("user_id") and row["user_id"] != user.id:
        raise ServiceError("Authorization request belongs to another user")
    client = await db.select_one("oauth_clients", {"client_id": f"eq.{row['client_id']}"})
    if client is None:
        raise ServiceError("Unknown client")
    csrf = secrets.token_urlsafe(32)
    await db.update("oauth_requests", {"id": f"eq.{request_id}"}, {"user_id": user.id, "csrf": csrf})
    return row | {"csrf": csrf, "user_id": user.id}, client["info"]


async def decide_consent(request_id: str, csrf: str, approve: bool, user: User) -> str:
    """Approve or deny a pending request; returns the client redirect URL. The request is single-use."""
    rows = await db.delete(
        "oauth_requests", {"id": f"eq.{request_id}", "user_id": f"eq.{user.id}", "expires_at": _not_expired()}
    )
    if not rows or not secrets.compare_digest(rows[0].get("csrf") or "", csrf or ""):
        raise ServiceError("Authorization request not found, expired or already answered")
    params = rows[0]["params"]
    if not approve:
        return construct_redirect_uri(
            params["redirect_uri"], error="access_denied", error_description="El usuario rechazó el acceso", state=params.get("state")
        )
    code = secrets.token_urlsafe(32)
    await db.insert(
        "oauth_codes",
        {
            "code_hash": hash_token(code),
            "client_id": rows[0]["client_id"],
            "user_id": user.id,
            "params": params,
            "expires_at": _iso(_now() + CODE_TTL),
        },
    )
    return construct_redirect_uri(params["redirect_uri"], code=code, state=params.get("state"))


async def list_connections(user: User) -> list[dict[str, Any]]:
    """Apps (OAuth clients) with a live refresh token for this user."""
    rows = await db.select(
        "oauth_tokens",
        {
            "user_id": f"eq.{user.id}",
            "kind": "eq.refresh",
            "expires_at": _not_expired(),
            "select": "client_id,created_at,expires_at,oauth_clients(info)",
            "order": "created_at.desc",
        },
    )
    seen: dict[str, dict[str, Any]] = {}
    for r in rows:
        if r["client_id"] in seen:
            continue
        info = (r.get("oauth_clients") or {}).get("info") or {}
        seen[r["client_id"]] = {
            "client_id": r["client_id"],
            "client_name": info.get("client_name") or "Aplicación sin nombre",
            "last_refreshed_at": r["created_at"],
            "expires_at": r["expires_at"],
        }
    return list(seen.values())


async def disconnect(user: User, client_id: str) -> None:
    await db.delete("oauth_tokens", {"user_id": f"eq.{user.id}", "client_id": f"eq.{client_id}"})


def client_display(info: dict[str, Any]) -> dict[str, Any]:
    redirect_hosts = sorted({str(u).split("/")[2] for u in info.get("redirect_uris") or [] if "://" in str(u)})
    return {"name": info.get("client_name") or "Una aplicación", "uri": info.get("client_uri"), "redirect_hosts": redirect_hosts}

