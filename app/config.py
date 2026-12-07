"""Settings loaded from environment variables / .env."""
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", env_file_encoding="utf-8", extra="ignore")

    # --- Server ---
    app_base_url: str = "http://localhost:8000"
    cors_origins: str = ""  # comma-separated list of sites allowed to POST the form
    admin_token: str = ""  # protects /admin endpoints; empty = admin endpoints disabled
    rate_limit_per_minute: int = 5
    # Process each lead before responding instead of in a background task. Needed on
    # serverless hosts (Vercel), which can freeze the function once the response is sent.
    # Turned on automatically when the VERCEL environment variable is present.
    process_inline: bool = False

    # --- LLM: Claude primary ---
    anthropic_api_key: str = ""
    claude_model: str = "claude-sonnet-5-5"
    claude_effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    claude_refusal_fallback: bool = True  # server-side fallback model on a safety refusal

    # --- LLM: free fallback (Google Gemini free tier) ---
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite,gemini-3.5-flash"  # comma-separated, tried in order

    # --- Ideal customer profile used in the scoring prompt ---
    icp_file: Path = ROOT / "config" / "icp.md"

    # --- Routing ---
    high_intent_min_score: int = 70

    # --- Supabase ---
    supabase_url: str = ""
    supabase_secret_key: str = ""  # sb_secret_... (or legacy service_role key). Server only!

    # --- HubSpot (free CRM, service key) ---
    hubspot_token: str = ""
    hubspot_deal_pipeline: str = "default"
    hubspot_deal_stage: str = "qualifiedtobuy"

    # --- Outreach email via SMTP (Gmail or Hostinger) ---
    email_mode: Literal["send", "draft"] = "draft"  # "send" auto-sends to high-intent leads
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 465
    smtp_username: str = ""
    smtp_password: str = ""
    email_from_name: str = "Sales Team"
    email_from_address: str = ""
    email_reply_to: str = ""
    email_signature: str = "Best regards,\nThe Team"
    sales_notify_email: str = ""  # internal alert for each high-intent lead

    # --- Cal.com ---
    calcom_booking_url: str = ""  # e.g. https://cal.com/yourname/discovery-call

    # --- Business name used in prompts and emails ---
    company_name: str = "Our Agency"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def supabase_enabled(self) -> bool:
        return bool(self.supabase_url and self.supabase_secret_key)

    @property
    def hubspot_enabled(self) -> bool:
        return bool(self.hubspot_token)

    @property
    def smtp_enabled(self) -> bool:
        return bool(self.smtp_username and self.smtp_password and self.email_from_address)


@lru_cache
def get_settings() -> Settings:
    return Settings()
