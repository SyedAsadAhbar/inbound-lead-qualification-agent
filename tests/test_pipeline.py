import uuid

import pytest

from app import enrichment, pipeline
from app.config import Settings
from app.models import LeadIn, Qualification
from app.scoring import score_with_rules


class FakeStore:
    def __init__(self):
        self.rows: dict[str, dict] = {}
        self.events: list[tuple[str, str]] = []

    async def insert_lead(self, row):
        for r in self.rows.values():
            if r["idempotency_key"] == row["idempotency_key"]:
                return r, False
        r = {"id": str(uuid.uuid4()), "status": "received", "email_status": None,
             "hubspot_contact_id": None, **row}
        self.rows[r["id"]] = r
        return r, True

    async def get(self, lead_id):
        return dict(self.rows[lead_id]) if lead_id in self.rows else None

    async def update(self, lead_id, fields):
        self.rows[lead_id].update(fields)

    async def event(self, lead_id, event, detail=None):
        self.events.append((lead_id, event))


def settings(**kw) -> Settings:
    base = dict(_env_file=None, supabase_url="x", supabase_secret_key="x", hubspot_token="tok",
                email_mode="send", smtp_username="u", smtp_password="p",
                email_from_address="sales@agency.com", calcom_booking_url="https://cal.com/me/call",
                anthropic_api_key="k")
    base.update(kw)
    return Settings(**base)


LEAD = LeadIn(name="Sara Khan", email="Sara@Acme.io", company="Acme", website="acme.io",
              budget="$5,000 - $15,000", timeline="Within 1 month",
              message="We want to automate lead qualification in HubSpot for 300 leads/month.")


def qual(score=85, intent="high", spam=False) -> Qualification:
    return Qualification(score=score, intent=intent, is_spam=spam, fit_summary="Good fit",
                         reasons=["budget"], red_flags=[], industry="SaaS",
                         estimated_company_size="50", use_case="lead qualification",
                         budget_signal="clear", urgency="immediate",
                         email_subject="Automating your lead flow",
                         email_body="Hi Sara,\n\nThanks for reaching out.")


@pytest.fixture
def patched(monkeypatch):
    calls = {"hubspot": 0, "emails": []}

    async def fake_enrich(website, email):
        return {"website": "https://acme.io/", "pages": [{"title": "Acme"}], "errors": [],
                "free_email": False, "email_domain": "acme.io"}

    async def fake_sync(s, lead, q, website, body):
        calls["hubspot"] += 1
        return "c1", "d1"

    async def fake_send(s, to, subject, body, bcc=None):
        calls["emails"].append((to, subject, body))

    monkeypatch.setattr(enrichment, "enrich", fake_enrich)
    monkeypatch.setattr(pipeline.hubspot, "sync_lead", fake_sync)
    monkeypatch.setattr(pipeline.mailer, "send_email", fake_send)
    return calls


def use_score(monkeypatch, q, provider="claude:test"):
    async def fake_qualify(s, lead, research):
        return q, provider, []
    monkeypatch.setattr(pipeline.scoring, "qualify", fake_qualify)


async def run(store, s, lead=LEAD):
    row, _ = await store.insert_lead(pipeline.lead_row(lead, "web_form"))
    await pipeline.process_lead(s, store, row["id"])
    return store.rows[row["id"]]


async def test_high_intent_goes_to_crm_and_emails_once(patched, monkeypatch):
    use_score(monkeypatch, qual())
    store, s = FakeStore(), settings()
    row = await run(store, s)
    assert row["route"] == "crm" and row["status"] == "routed"
    assert row["hubspot_deal_id"] == "d1" and row["email_status"] == "sent"
    assert patched["hubspot"] == 1 and len(patched["emails"]) == 1
    to, subject, body = patched["emails"][0]
    assert to == "sara@acme.io"
    assert "https://cal.com/me/call?name=Sara+Khan&email=sara%40acme.io" in body

    # Retrying the same lead must not create CRM records or send email again.
    store.rows[row["id"]].update(status="received", route=None)
    await pipeline.process_lead(s, store, row["id"])
    assert patched["hubspot"] == 1 and len(patched["emails"]) == 1


async def test_low_intent_goes_to_nurture(patched, monkeypatch):
    use_score(monkeypatch, qual(score=30, intent="low"))
    row = await run(FakeStore(), settings())
    assert row["route"] == "nurture" and row["nurture_status"] == "pending"
    assert patched["hubspot"] == 0 and patched["emails"] == []


async def test_spam_is_not_nurtured_or_emailed(patched, monkeypatch):
    use_score(monkeypatch, qual(score=90, intent="high", spam=True))
    row = await run(FakeStore(), settings())
    assert row["route"] == "nurture" and row["nurture_status"] is None
    assert patched["emails"] == []


async def test_rules_score_never_auto_emails(patched, monkeypatch):
    use_score(monkeypatch, qual(), provider="rules")
    row = await run(FakeStore(), settings())
    assert row["route"] == "nurture" and patched["emails"] == []


async def test_draft_mode_does_not_send(patched, monkeypatch):
    use_score(monkeypatch, qual())
    row = await run(FakeStore(), settings(email_mode="draft"))
    assert row["route"] == "crm" and row["email_status"] == "disabled"
    assert patched["emails"] == [] and "Hi Sara" in row["email_body"]


async def test_hubspot_failure_still_routes_and_records_error(patched, monkeypatch):
    use_score(monkeypatch, qual())

    async def boom(*a, **k):
        raise RuntimeError("hubspot down")
    monkeypatch.setattr(pipeline.hubspot, "sync_lead", boom)
    row = await run(FakeStore(), settings())
    assert row["route"] == "crm" and "hubspot down" in row["error"]
    assert row["email_status"] == "sent"


async def test_scoring_crash_marks_failed(patched, monkeypatch):
    async def boom(*a, **k):
        raise RuntimeError("nope")
    monkeypatch.setattr(pipeline.scoring, "qualify", boom)
    row = await run(FakeStore(), settings())
    assert row["status"] == "failed" and "nope" in row["error"]


async def test_duplicate_submission_is_deduplicated():
    store = FakeStore()
    _, created1 = await store.insert_lead(pipeline.lead_row(LEAD, "web_form"))
    again = LEAD.model_copy(update={"message": "  " + LEAD.message.upper() + " "})
    _, created2 = await store.insert_lead(pipeline.lead_row(again, "web_form"))
    assert created1 and not created2


def test_rules_score_is_capped_below_high():
    q = score_with_rules(LEAD, {"free_email": False, "pages": [{}]})
    assert q.intent != "high" and q.score <= 65
