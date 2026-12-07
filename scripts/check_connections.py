"""Check every configured service without changing or sending anything.

Run:  .\\.venv\\Scripts\\python scripts\\check_connections.py
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.mailer import smtp_connection  # noqa: E402

s = get_settings()
OK, FAIL, SKIP = "OK  ", "FAIL", "SKIP"


def show(status, name, detail=""):
    print(f"[{status}] {name}: {detail}")


async def check_supabase(c: httpx.AsyncClient):
    if not s.supabase_enabled:
        return show(SKIP, "Supabase", "not configured")
    h = {"apikey": s.supabase_secret_key}
    if not s.supabase_secret_key.startswith("sb_secret_"):
        h["Authorization"] = f"Bearer {s.supabase_secret_key}"
    r = await c.get(f"{s.supabase_url}/rest/v1/leads", params={"select": "id", "limit": 1}, headers=h)
    show(OK if r.status_code == 200 else FAIL, "Supabase", f"HTTP {r.status_code} {r.text[:200] if r.status_code != 200 else 'leads table readable'}")


async def check_gemini(c: httpx.AsyncClient):
    if not s.gemini_api_key:
        return show(SKIP, "Gemini", "no key")
    r = await c.post(
        f"https://generativelanguage.googleapis.com/v1beta/models/{s.gemini_model.split(",")[0].strip()}:generateContent",
        headers={"x-goog-api-key": s.gemini_api_key},
        json={"contents": [{"parts": [{"text": "Reply with the word ok"}]}]},
    )
    show(OK if r.status_code == 200 else FAIL, f"Gemini ({s.gemini_model})", f"HTTP {r.status_code} {r.text[:300] if r.status_code != 200 else 'model answered'}")


async def check_claude():
    if not s.anthropic_api_key:
        return show(SKIP, "Claude", "no key (Gemini will be used)")
    import anthropic
    try:
        await anthropic.AsyncAnthropic(api_key=s.anthropic_api_key).models.retrieve(s.claude_model)
        show(OK, "Claude", f"{s.claude_model} available")
    except anthropic.APIError as e:
        show(FAIL, "Claude", str(e)[:300])


async def check_hubspot(c: httpx.AsyncClient):
    if not s.hubspot_enabled:
        return show(SKIP, "HubSpot", "no token")
    h = {"Authorization": f"Bearer {s.hubspot_token}"}
    for obj in ("contacts", "deals", "notes"):
        r = await c.get(f"https://api.hubapi.com/crm/v3/objects/{obj}", params={"limit": 1}, headers=h)
        show(OK if r.status_code == 200 else FAIL, f"HubSpot {obj} read", f"HTTP {r.status_code} {r.text[:250] if r.status_code != 200 else ''}")
    r = await c.get("https://api.hubapi.com/crm/v3/pipelines/deals", headers=h)
    if r.status_code == 200:
        for p in r.json().get("results", []):
            stages = ", ".join(st["id"] for st in p["stages"])
            mark = "  <- configured" if p["id"] == s.hubspot_deal_pipeline else ""
            print(f"       pipeline '{p['id']}' ({p['label']}): stages {stages}{mark}")
    else:
        show(FAIL, "HubSpot pipelines", f"HTTP {r.status_code} {r.text[:200]}")


def check_smtp():
    if not s.smtp_enabled:
        return show(SKIP, "SMTP", "not configured")
    try:
        with smtp_connection(s):
            pass
        show(OK, f"SMTP {s.smtp_host}", "login succeeded (nothing sent)")
    except Exception as e:  # noqa: BLE001
        show(FAIL, f"SMTP {s.smtp_host}", f"{e.__class__.__name__}: {str(e)[:300]}")


async def main():
    async with httpx.AsyncClient(timeout=90) as c:
        await check_supabase(c)
        await check_claude()
        await check_gemini(c)
        await check_hubspot(c)
    await asyncio.to_thread(check_smtp)
    show(OK if s.calcom_booking_url else SKIP, "Cal.com link", s.calcom_booking_url or "not set")
    print(f"\nEMAIL_MODE={s.email_mode}  COMPANY_NAME={s.company_name!r}")


asyncio.run(main())
