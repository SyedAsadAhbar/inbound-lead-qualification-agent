"""HubSpot free CRM: upsert contact, create an associated deal and note.

Needs a HubSpot service key (Development > Keys > Service keys) with scopes:
  crm.objects.contacts.read, crm.objects.contacts.write,
  crm.objects.deals.read, crm.objects.deals.write
"""
from __future__ import annotations

import html
import logging
from datetime import datetime, timezone

import httpx

from .config import Settings
from .models import LeadIn, Qualification

log = logging.getLogger(__name__)
BASE = "https://api.hubapi.com"

# HubSpot-defined association type ids
DEAL_TO_CONTACT = 3
NOTE_TO_CONTACT = 202
NOTE_TO_DEAL = 214


class HubSpotError(RuntimeError):
    pass


def _split_name(name: str) -> tuple[str, str]:
    parts = name.split(maxsplit=1)
    return parts[0], parts[1] if len(parts) > 1 else ""


def _assoc(to_id: str, type_id: int) -> dict:
    return {"to": {"id": to_id},
            "types": [{"associationCategory": "HUBSPOT_DEFINED", "associationTypeId": type_id}]}


async def _request(client: httpx.AsyncClient, method: str, path: str, **kw) -> dict:
    r = await client.request(method, BASE + path, **kw)
    if r.status_code >= 400:
        raise HubSpotError(f"{method} {path} -> {r.status_code}: {r.text[:400]}")
    return r.json() if r.content else {}


async def sync_lead(settings: Settings, lead: LeadIn, q: Qualification, website: str | None,
                    email_body: str) -> tuple[str, str]:
    """Returns (contact_id, deal_id)."""
    headers = {"Authorization": f"Bearer {settings.hubspot_token}"}
    first, last = _split_name(lead.name)
    props = {
        "email": lead.email.lower(),
        "firstname": first,
        "lastname": last,
        "company": lead.company or "",
        "website": website or "",
        "phone": lead.phone or "",
        "jobtitle": lead.job_title or "",
    }
    props = {k: v for k, v in props.items() if v}

    async with httpx.AsyncClient(timeout=20.0, headers=headers) as client:
        found = await _request(client, "POST", "/crm/v3/objects/contacts/search", json={
            "filterGroups": [{"filters": [{"propertyName": "email", "operator": "EQ",
                                           "value": lead.email.lower()}]}],
            "limit": 1,
        })
        if found.get("results"):
            contact_id = found["results"][0]["id"]
            await _request(client, "PATCH", f"/crm/v3/objects/contacts/{contact_id}",
                           json={"properties": props})
        else:
            created = await _request(client, "POST", "/crm/v3/objects/contacts", json={
                "properties": {**props, "lifecyclestage": "salesqualifiedlead"},
            })
            contact_id = created["id"]

        deal = await _request(client, "POST", "/crm/v3/objects/deals", json={
            "properties": {
                "dealname": f"{lead.company or lead.name} — inbound (score {q.score})",
                "pipeline": settings.hubspot_deal_pipeline,
                "dealstage": settings.hubspot_deal_stage,
            },
            "associations": [_assoc(contact_id, DEAL_TO_CONTACT)],
        })
        deal_id = deal["id"]

        e = html.escape
        note = (
            f"<p><b>AI lead score: {q.score}/100 ({q.intent} intent)</b></p>"
            f"<p>{e(q.fit_summary)}</p>"
            f"<p><b>Use case:</b> {e(q.use_case)}<br><b>Industry:</b> {e(q.industry)}"
            f"<br><b>Size:</b> {e(q.estimated_company_size)}<br><b>Budget:</b> {e(q.budget_signal)}"
            f" ({e(lead.budget or 'n/a')})<br><b>Urgency:</b> {e(q.urgency)}</p>"
            f"<p><b>Why:</b></p><ul>{''.join(f'<li>{e(r)}</li>' for r in q.reasons)}</ul>"
            f"<p><b>Red flags:</b></p><ul>{''.join(f'<li>{e(r)}</li>' for r in q.red_flags) or '<li>none</li>'}</ul>"
            f"<p><b>Lead message:</b><br>{e(lead.message)}</p>"
            f"<p><b>Outreach email ({e(q.email_subject)}):</b><br>{e(email_body).replace(chr(10), '<br>')}</p>"
        )
        await _request(client, "POST", "/crm/v3/objects/notes", json={
            "properties": {"hs_note_body": note,
                           "hs_timestamp": datetime.now(timezone.utc).isoformat()},
            "associations": [_assoc(contact_id, NOTE_TO_CONTACT), _assoc(deal_id, NOTE_TO_DEAL)],
        })
    return contact_id, deal_id
