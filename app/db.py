"""Thin async client for Supabase PostgREST, authenticated with the secret key."""

from typing import Any

import httpx

from .config import settings


class DBError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


class Database:
    def __init__(self) -> None:
        self._client: httpx.AsyncClient | None = None

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                base_url=f"{settings.supabase_url}/rest/v1",
                headers={
                    "apikey": settings.supabase_secret_key,
                    "Content-Type": "application/json",
                },
                timeout=20.0,
            )
        return self._client

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    @staticmethod
    def _check(response: httpx.Response) -> Any:
        if response.status_code >= 400:
            try:
                body = response.json()
                message = body.get("message") or body.get("details") or response.text
            except ValueError:
                message = response.text
            raise DBError(response.status_code, message)
        if not response.content:
            return None
        return response.json()

    async def select(self, table: str, params: dict[str, str]) -> list[dict[str, Any]]:
        return self._check(await self.client.get(f"/{table}", params=params))

    async def select_one(self, table: str, params: dict[str, str]) -> dict[str, Any] | None:
        rows = await self.select(table, {**params, "limit": "1"})
        return rows[0] if rows else None

    async def insert(self, table: str, rows: dict | list[dict]) -> list[dict[str, Any]]:
        return self._check(
            await self.client.post(f"/{table}", json=rows, headers={"Prefer": "return=representation"})
        )

    async def update(self, table: str, filters: dict[str, str], values: dict) -> list[dict[str, Any]]:
        return self._check(
            await self.client.patch(
                f"/{table}", params=filters, json=values, headers={"Prefer": "return=representation"}
            )
        )

    async def delete(self, table: str, filters: dict[str, str]) -> list[dict[str, Any]]:
        return self._check(
            await self.client.delete(f"/{table}", params=filters, headers={"Prefer": "return=representation"})
        )

    async def rpc(self, function: str, args: dict) -> Any:
        return self._check(await self.client.post(f"/rpc/{function}", json=args))


db = Database()
