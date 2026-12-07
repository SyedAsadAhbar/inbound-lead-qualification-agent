"""FastAPI app: lead form, intake webhook, health and admin endpoints."""
from __future__ import annotations

import asyncio
import hmac
import logging
import os
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from .config import get_settings
from .db import LeadStore
from .models import LeadIn
from .pipeline import lead_row, process_lead

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("leads")
STATIC = Path(__file__).parent / "static"


async def _recover(app: FastAPI) -> None:
    """Finish leads left half-processed by a previous run (crash, restart)."""
    settings, store = app.state.settings, app.state.store
    try:
        for row in await store.unfinished():
            log.info("recovering unfinished lead %s (status %s)", row["id"], row["status"])
            await process_lead(settings, store, row["id"])
    except Exception:  # noqa: BLE001
        log.exception("recovery pass failed")


def _inline(settings) -> bool:
    return settings.process_inline or bool(os.environ.get("VERCEL"))


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    if not settings.supabase_enabled:
        raise RuntimeError("SUPABASE_URL and SUPABASE_SECRET_KEY must be set (see .env.example)")
    app.state.settings = settings
    app.state.store = LeadStore(settings)
    log.info("LLM: claude=%s gemini=%s | hubspot=%s | email_mode=%s smtp=%s",
             bool(settings.anthropic_api_key), bool(settings.gemini_api_key),
             settings.hubspot_enabled, settings.email_mode, settings.smtp_enabled)
    # On serverless each lead finishes inside its own request, and a startup task could be
    # frozen halfway, so recovery only runs on a long-lived server. Use the admin retry instead.
    task = None if _inline(settings) else asyncio.create_task(_recover(app))
    yield
    if task:
        task.cancel()
    await app.state.store.close()


app = FastAPI(title="Inbound Lead Qualification Agent", lifespan=lifespan)

_settings = get_settings()
if _settings.cors_origin_list:
    app.add_middleware(CORSMiddleware, allow_origins=_settings.cors_origin_list,
                       allow_methods=["POST", "GET"], allow_headers=["Content-Type"])

# Simple in-memory per-IP rate limit (fine for a single server process).
_hits: dict[str, deque] = defaultdict(deque)


def _rate_limited(ip: str, per_minute: int) -> bool:
    now = time.monotonic()
    q = _hits[ip]
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= per_minute:
        return True
    q.append(now)
    return False


@app.get("/")
async def form_page():
    return FileResponse(STATIC / "form.html")


@app.get("/health")
async def health():
    return {"ok": True}


@app.post("/api/leads", status_code=202)
async def submit_lead(lead: LeadIn, request: Request, background: BackgroundTasks):
    settings, store = request.app.state.settings, request.app.state.store
    ip = request.client.host if request.client else "unknown"
    if _rate_limited(ip, settings.rate_limit_per_minute):
        raise HTTPException(429, "Too many submissions, please try again in a minute.")
    if lead.fax:  # honeypot filled -> bot. Pretend success, store nothing.
        log.info("honeypot triggered from %s", ip)
        return {"ok": True}

    row, created = await store.insert_lead(lead_row(lead, "web_form"))
    if created:
        await store.event(row["id"], "received", {"source": "web_form"})
        if _inline(settings):
            await process_lead(settings, store, row["id"])
        else:
            background.add_task(process_lead, settings, store, row["id"])
    return {"ok": True, "lead_id": row["id"], "duplicate": not created}


def _check_admin(token: str | None) -> None:
    expected = get_settings().admin_token
    if not expected or not token or not hmac.compare_digest(token, expected):
        raise HTTPException(401, "unauthorized")


@app.post("/admin/leads/{lead_id}/retry")
async def retry_lead(lead_id: str, request: Request, background: BackgroundTasks,
                     x_admin_token: str | None = Header(default=None)):
    """Re-run a failed lead from the start (emails already sent are never re-sent)."""
    _check_admin(x_admin_token)
    store = request.app.state.store
    row = await store.get(lead_id)
    if not row:
        raise HTTPException(404, "lead not found")
    await store.update(lead_id, {"status": "received", "route": None, "error": None})
    await store.event(lead_id, "retry_requested")
    if _inline(request.app.state.settings):
        await process_lead(request.app.state.settings, store, lead_id)
    else:
        background.add_task(process_lead, request.app.state.settings, store, lead_id)
    return {"ok": True}
