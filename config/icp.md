# Ideal Customer Profile — AI Automation Agency

Edit this file to change how leads are scored. It is inserted into the scoring prompt as-is.

## What we sell
Custom AI and workflow automation: AI agents, lead qualification and CRM automation,
customer support bots (web/WhatsApp), document processing, internal tools that connect
business apps (HubSpot, Google Workspace, Slack, Shopify, etc.).
Typical projects: $2,000–$25,000 one-off builds, plus optional monthly retainers.

## Ideal customer
- Small and mid-sized businesses, roughly 10–500 employees.
- Industries that fit well: B2B services, SaaS, e-commerce, agencies, real estate,
  healthcare clinics, education, logistics.
- Has a concrete, repetitive process they want automated (named tools, volumes, pain).
- Decision maker or close to one (founder, CEO, COO, head of ops/sales/marketing).
- Clear budget (≥ $2,000) and a timeline within ~3 months.

## Scoring guide (0–100)
- 80–100: strong fit — clear use case, real company, budget ≥ $2k, wants to start within 3 months.
- 60–79: good fit with one gap (vague budget, or timeline unknown).
- 40–59: possible fit — interested but vague, very small company, or early research.
- 0–39: poor fit — students, job seekers, vendors pitching us, no budget, unrelated requests.
- Spam, SEO/link-building pitches, or gibberish: score 0–10 and mark is_spam = true.

Intent: "high" only if score ≥ 70 and there is a real business need; "medium" for 40–69; "low" below 40.
