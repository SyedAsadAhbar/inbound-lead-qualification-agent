# Inbound Lead Qualification & Research Agent

A FastAPI service that takes an inbound lead from a website form, researches the lead's
company website, scores the lead with Claude (structured JSON output), and routes it:

- **High intent** → HubSpot (contact + deal + note with the AI analysis) → personalized
  outreach email with a Cal.com booking link (auto-sent over SMTP, e.g. Gmail, or saved as a draft).
- **Medium / low intent** → kept in Supabase Postgres with `nurture_status = 'pending'`
  for nurture campaigns.

Every lead and every step is logged in Supabase (`leads` + `lead_events`), whatever the route.

```
Website form ──POST /api/leads──► FastAPI ──► Supabase: insert lead (dedupe)
                                     │
                                     ▼ background task
                            1. Enrich: scrape company site (homepage + /about)
                            2. Score:  Claude → Gemini free tier → rules (fallback chain)
                            3. Route:
                               high  ─► HubSpot contact/deal/note ─► email + Cal.com link
                                         ─► internal alert to sales
                               other ─► Supabase nurture list
```

## Free-tier stack

| Part | Service | Cost |
|---|---|---|
| Server | FastAPI on your PC (ngrok to expose it) | free |
| AI scoring | Claude API (`claude-sonnet-5-5`) | paid per use, a few dollars covers hundreds of leads |
| AI fallback | Google Gemini free tier (`gemini-3.5-flash-lite`, then `gemini-3.5-flash`) | free |
| Research | Direct scrape of the lead's website | free |
| Database | Supabase free tier | free |
| CRM | HubSpot free CRM (service key) | free |
| Email | Gmail SMTP with an App Password (or any SMTP, e.g. Hostinger) | free, ~500 emails/day |
| Booking | Cal.com free | free |

With no Anthropic key the service runs entirely free on Gemini. With neither key it still
works using simple rules, but rules-scored leads are never auto-emailed.

## Setup (Windows / PowerShell)

1. **Install** (Python 3.11+):
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\pip install -r requirements.txt
   ```
2. **Configure**: copy `.env.example` to `.env` and fill it in:
   - `SUPABASE_URL` and `SUPABASE_SECRET_KEY`: create a free Supabase project, run
     `supabase/migrations/*.sql` in its SQL editor, then copy Project Settings → API Keys → *Secret key*.
   - `ANTHROPIC_API_KEY` (paid) and/or `GEMINI_API_KEY` (free, from aistudio.google.com/apikey).
   - `HUBSPOT_TOKEN`: HubSpot → Development → Keys → Service keys → create a key with
     scopes `crm.objects.contacts.read/write` and `crm.objects.deals.read/write`.
   - SMTP: for Gmail, turn on 2-step verification and create an App Password
     (Google Account → Security → App passwords). Host `smtp.gmail.com`, port 465.
   - `CALCOM_BOOKING_URL`: your Cal.com event link.
   - Edit `config/icp.md` to describe your services and ideal customer. This drives the scoring.
   - Check everything: `.\.venv\Scripts\python scripts\check_connections.py` (tests each
     service without sending anything).
3. **Run**:
   ```powershell
   .\.venv\Scripts\uvicorn app.main:app --reload --port 8000
   ```
   Open http://localhost:8000 for the form.
4. **Expose publicly for testing** (optional): `ngrok http 8000`, then use the ngrok URL.

### Deploy to Vercel (free Hobby plan)
1. Import this GitHub repo in Vercel (framework preset: FastAPI; it finds `app/main.py`).
2. Add every variable from your `.env` under Project → Settings → Environment Variables
   (mark the keys *Sensitive*). Never commit `.env`; the repo can stay public.
3. Deploy. On Vercel each lead is processed before the form gets its answer (Vercel can
   freeze background work after a response), so a submission takes ~10–60 s. `vercel.json`
   allows up to 300 s. Startup crash recovery is off there; use the admin retry endpoint instead.

### Going live with emails
Start with `EMAIL_MODE=draft`. Submit some test leads and read the drafts in the Supabase
`leads` table (`email_subject`, `email_body`) or in the HubSpot note. When you're happy with
them, set `EMAIL_MODE=send`. Emails are sent at most once per lead, even on retries.

## Embedding the form on your own website
Either link to this server's `/` page, or POST JSON from your site's form:

```js
fetch("https://YOUR-SERVER/api/leads", {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ name, email, company, website, phone, job_title,
                         company_size, budget, timeline, message })
});
```
Add your site's origin to `CORS_ORIGINS`. Required fields: `name`, `email`, `message`.

## API
| Method | Path | Notes |
|---|---|---|
| GET | `/` | Lead form |
| POST | `/api/leads` | Submit a lead. Returns `202 {lead_id, duplicate}`. Same email + message on the same day is deduplicated. |
| GET | `/health` | Health check |
| POST | `/admin/leads/{id}/retry` | Re-run a failed lead. Header `X-Admin-Token: <ADMIN_TOKEN>` |

## Reliability and safety
- **Crash recovery**: on startup, leads stuck mid-pipeline for more than 5 minutes are finished.
- **No duplicates**: idempotency key per submission; HubSpot sync and email are skipped if
  already done for that lead.
- **SSRF-safe scraping**: the lead's URL is untrusted, so every request and redirect must
  resolve to a public IP address, with size and time limits.
- **Prompt-injection aware**: form text and scraped pages are passed as data in tagged blocks,
  and the model is told to treat instructions inside them as a red flag.
- **Spam**: hidden honeypot field, per-IP rate limit, and an `is_spam` flag from the model
  (spam is never emailed or added to nurture).
- **Secrets**: Supabase tables have RLS on with no public policies; only the server's secret key
  can read or write them.

## Useful Supabase queries
```sql
-- Nurture list
select name, email, company, score, qualification->>'fit_summary' as summary
from leads where route = 'nurture' and nurture_status = 'pending' order by score desc;

-- Failures to look at
select id, email, error, created_at from leads where status = 'failed' or error is not null;
```

## Tests
```powershell
.\.venv\Scripts\python -m pytest -q
```

## Roadmap
- Phase 2: WhatsApp Business Cloud API webhook as a second lead source (`source = 'whatsapp'`).
- Nurture campaign sender (scheduled job reading `nurture_status = 'pending'`).
