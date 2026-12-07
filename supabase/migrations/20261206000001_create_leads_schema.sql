-- Leads schema for the inbound lead qualification agent.
-- Run this once in your Supabase project's SQL editor (or with `supabase db push`).

create table public.leads (
  id uuid primary key default gen_random_uuid(),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  idempotency_key text not null unique,
  source text not null default 'web_form' check (source in ('web_form','whatsapp','api')),
  name text not null,
  email text not null check (email = lower(email)),
  phone text,
  company text,
  website text,
  job_title text,
  company_size text,
  budget text,
  timeline text,
  message text,
  enrichment jsonb not null default '{}'::jsonb,
  score smallint check (score between 0 and 100),
  intent text check (intent in ('high','medium','low')),
  qualification jsonb not null default '{}'::jsonb,
  llm_provider text,
  route text check (route in ('crm','nurture','failed')),
  status text not null default 'received'
    check (status in ('received','enriched','scored','routed','failed')),
  hubspot_contact_id text,
  hubspot_deal_id text,
  email_subject text,
  email_body text,
  email_status text check (email_status in ('sent','failed','skipped','disabled')),
  email_sent_at timestamptz,
  nurture_status text check (nurture_status in ('pending','enrolled','converted','unsubscribed')),
  error text
);

create index leads_email_idx on public.leads (email);
create index leads_created_at_idx on public.leads (created_at desc);
create index leads_nurture_idx on public.leads (nurture_status) where route = 'nurture';

create table public.lead_events (
  id bigint generated always as identity primary key,
  lead_id uuid not null references public.leads(id) on delete cascade,
  created_at timestamptz not null default now(),
  event text not null,
  detail jsonb not null default '{}'::jsonb
);
create index lead_events_lead_id_idx on public.lead_events (lead_id, created_at);

create or replace function public.set_updated_at() returns trigger
language plpgsql set search_path = '' as $$
begin
  new.updated_at = now();
  return new;
end $$;

create trigger leads_set_updated_at before update on public.leads
for each row execute function public.set_updated_at();

-- Server-only access: RLS on with no policies, and no grants for the public API roles.
-- The FastAPI server uses the project's secret key, which bypasses RLS.
alter table public.leads enable row level security;
alter table public.lead_events enable row level security;
revoke all on public.leads, public.lead_events from anon, authenticated;
