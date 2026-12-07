"""The lead pipeline: enrich -> score -> route (HubSpot + email, or Supabase nurture).

Each step saves its result to Supabase before the next one runs, so a lead that fails
halfway can be retried without re-sending emails or creating duplicate CRM records.
"""
from __future__ import annotations

import hashlib
import logging
from datetime import datetime, timezone

from . import enrichment as enrich_mod
from . import hubspot, mailer, scoring
from .config import Settings
from .db import LeadStore
from .models import LeadIn, Qualification

log = logging.getLogger(__name__)

LEAD_FIELDS = ("name", "email", "phone", "company", "website", "job_title", "company_size",
               "budget", "timeline", "message")


def idempotency_key(lead: LeadIn) -> str:
    """Same email + same message on the same day = same lead (double-clicks, retries)."""
    day = datetime.now(timezone.utc).date().isoformat()
    raw = f"{lead.email.lower()}|{' '.join(lead.message.lower().split())}|{day}"
    return hashlib.sha256(raw.encode()).hexdigest()


def lead_row(lead: LeadIn, source: str) -> dict:
    row = {f: getattr(lead, f) for f in LEAD_FIELDS}
    row["email"] = lead.email.lower()
    row["source"] = source
    row["idempotency_key"] = idempotency_key(lead)
    return row


def lead_from_row(row: dict) -> LeadIn:
    return LeadIn(**{f: row.get(f) for f in LEAD_FIELDS})


def is_high_intent(settings: Settings, q: Qualification, provider: str) -> bool:
    return (
        q.intent == "high"
        and q.score >= settings.high_intent_min_score
        and not q.is_spam
        and provider != "rules"  # never auto-email on a rules-only score
    )


async def process_lead(settings: Settings, store: LeadStore, lead_id: str) -> None:
    row = await store.get(lead_id)
    if not row:
        log.error("lead %s not found", lead_id)
        return
    if row["status"] in ("routed", "failed"):
        return
    lead = lead_from_row(row)
    try:
        await _run(settings, store, row, lead)
    except Exception as e:  # noqa: BLE001 - record any failure on the lead, then re-raise for logs
        log.exception("pipeline failed for lead %s", lead_id)
        await store.update(lead_id, {"status": "failed", "route": "failed",
                                     "error": f"{e.__class__.__name__}: {str(e)[:500]}"})
        await store.event(lead_id, "failed", {"error": str(e)[:500]})


async def _run(settings: Settings, store: LeadStore, row: dict, lead: LeadIn) -> None:
    lead_id = row["id"]

    # 1. Enrichment
    if row["status"] == "received":
        research = await enrich_mod.enrich(lead.website, lead.email)
        await store.update(lead_id, {"enrichment": research, "status": "enriched"})
        await store.event(lead_id, "enriched", {"website": research.get("website"),
                                                "pages": len(research["pages"]),
                                                "errors": research["errors"]})
        row = {**row, "enrichment": research, "status": "enriched"}

    # 2. Scoring
    if row["status"] == "enriched":
        q, provider, errors = await scoring.qualify(settings, lead, row["enrichment"])
        body = mailer.compose_body(settings, q.email_body, lead.name, lead.email)
        fields = {
            "score": q.score, "intent": q.intent, "qualification": q.model_dump(),
            "llm_provider": provider, "email_subject": q.email_subject, "email_body": body,
            "status": "scored",
        }
        await store.update(lead_id, fields)
        await store.event(lead_id, "scored", {"score": q.score, "intent": q.intent,
                                              "provider": provider, "provider_errors": errors})
        row = {**row, **fields}

    q = Qualification(**row["qualification"])
    provider = row["llm_provider"]

    # 3. Routing
    if is_high_intent(settings, q, provider):
        await _route_high(settings, store, row, lead, q)
    else:
        await store.update(lead_id, {
            "route": "nurture",
            "nurture_status": None if q.is_spam else "pending",
            "email_status": "skipped",
            "status": "routed",
        })
        await store.event(lead_id, "routed", {"route": "nurture", "spam": q.is_spam})


async def _route_high(settings: Settings, store: LeadStore, row: dict, lead: LeadIn,
                      q: Qualification) -> None:
    lead_id = row["id"]
    errors: list[str] = []

    # HubSpot (skip if a previous attempt already created the records)
    if settings.hubspot_enabled and not row.get("hubspot_contact_id"):
        try:
            contact_id, deal_id = await hubspot.sync_lead(
                settings, lead, q, row.get("enrichment", {}).get("website"), row["email_body"])
            await store.update(lead_id, {"hubspot_contact_id": contact_id, "hubspot_deal_id": deal_id})
            row = {**row, "hubspot_contact_id": contact_id, "hubspot_deal_id": deal_id}
            await store.event(lead_id, "hubspot_synced", {"contact_id": contact_id, "deal_id": deal_id})
        except Exception as e:  # noqa: BLE001
            errors.append(f"hubspot: {e}")
            await store.event(lead_id, "hubspot_failed", {"error": str(e)[:500]})
    elif not settings.hubspot_enabled:
        await store.event(lead_id, "hubspot_skipped", {"reason": "HUBSPOT_TOKEN not set"})

    # Outreach email (never twice)
    email_status = row.get("email_status")
    if email_status != "sent":
        if settings.email_mode == "send" and settings.smtp_enabled:
            try:
                await mailer.send_email(settings, lead.email, row["email_subject"], row["email_body"])
                await store.update(lead_id, {"email_status": "sent",
                                             "email_sent_at": datetime.now(timezone.utc).isoformat()})
                await store.event(lead_id, "email_sent", {"to": lead.email})
            except Exception as e:  # noqa: BLE001
                errors.append(f"email: {e}")
                await store.update(lead_id, {"email_status": "failed"})
                await store.event(lead_id, "email_failed", {"error": str(e)[:500]})
        else:
            await store.update(lead_id, {"email_status": "disabled"})
            await store.event(lead_id, "email_drafted", {"reason": "EMAIL_MODE=draft or SMTP not set"})

    # Internal alert for the sales team
    if settings.sales_notify_email and settings.smtp_enabled:
        try:
            await mailer.send_email(
                settings, settings.sales_notify_email,
                f"[Hot lead {q.score}/100] {lead.name} — {lead.company or lead.email}",
                f"{q.fit_summary}\n\nUse case: {q.use_case}\nBudget: {lead.budget or 'n/a'} "
                f"({q.budget_signal})\nUrgency: {q.urgency}\nEmail: {lead.email}\nPhone: {lead.phone or 'n/a'}\n"
                f"HubSpot deal: {row.get('hubspot_deal_id') or 'see CRM'}\n\nMessage:\n{lead.message}",
            )
        except Exception as e:  # noqa: BLE001
            await store.event(lead_id, "notify_failed", {"error": str(e)[:300]})

    await store.update(lead_id, {"route": "crm", "status": "routed",
                                 "error": "; ".join(errors)[:1000] or None})
    await store.event(lead_id, "routed", {"route": "crm", "errors": errors})
