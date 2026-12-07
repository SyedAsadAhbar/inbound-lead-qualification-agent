"""Supabase Postgres access through its REST API (PostgREST), using the server secret key."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from .config import Settings

log = logging.getLogger(__name__)


class DBError(RuntimeError):
    pass


class LeadStore:
    def __init__(self, settings: Settings):
        key = settings.supabase_secret_key
        headers = {"apikey": key, "Content-Type": "application/json"}
        if not key.startswith("sb_secret_"):  # legacy service_role JWT also needs the bearer header
            headers["Authorization"] = f"Bearer {key}"
        self._client = httpx.AsyncClient(base_url=settings.supabase_url.rstrip("/") + "/rest/v1",
                                         headers=headers, timeout=15.0)

    async def close(self) -> None:
        await self._client.aclose()

    async def _check(self, r: httpx.Response) -> Any:
        if r.status_code >= 400:
            raise DBError(f"Supabase {r.request.method} {r.request.url.path} -> {r.status_code}: {r.text[:300]}")
        return r.json() if r.content else None

    async def insert_lead(self, row: dict) -> tuple[dict, bool]:
        """Insert; if idempotency_key exists, return the existing row. Returns (row, created)."""
        r = await self._client.post(
            "/leads", params={"on_conflict": "idempotency_key"}, json=row,
            headers={"Prefer": "return=representation,resolution=ignore-duplicates"},
        )
        rows = await self._check(r)
        if rows:
            return rows[0], True
        existing = await self.get_by_key(row["idempotency_key"])
        if not existing:
            raise DBError("insert ignored but existing row not found")
        return existing, False

    async def get_by_key(self, key: str) -> dict | None:
        r = await self._client.get("/leads", params={"idempotency_key": f"eq.{key}", "limit": 1})
        rows = await self._check(r)
        return rows[0] if rows else None

    async def get(self, lead_id: str) -> dict | None:
        r = await self._client.get("/leads", params={"id": f"eq.{lead_id}", "limit": 1})
        rows = await self._check(r)
        return rows[0] if rows else None

    async def update(self, lead_id: str, fields: dict) -> None:
        r = await self._client.patch("/leads", params={"id": f"eq.{lead_id}"}, json=fields,
                                     headers={"Prefer": "return=minimal"})
        await self._check(r)

    async def event(self, lead_id: str, event: str, detail: dict | None = None) -> None:
        try:
            r = await self._client.post("/lead_events", json={"lead_id": lead_id, "event": event,
                                                              "detail": detail or {}},
                                        headers={"Prefer": "return=minimal"})
            await self._check(r)
        except (httpx.HTTPError, DBError) as e:  # audit log must never break the pipeline
            log.warning("could not write event %s for %s: %s", event, lead_id, e)

    async def unfinished(self, older_than_minutes: int = 5, limit: int = 50) -> list[dict]:
        """Leads that were received but never routed (e.g. server restarted mid-pipeline)."""
        cutoff = (datetime.now(timezone.utc) - timedelta(minutes=older_than_minutes)).isoformat()
        r = await self._client.get("/leads", params={
            "status": "in.(received,enriched,scored)",
            "created_at": f"lt.{cutoff}",
            "order": "created_at.asc", "limit": limit,
        })
        return await self._check(r) or []
