"""Request and LLM output models."""
from typing import Literal

from pydantic import BaseModel, EmailStr, Field, field_validator


class LeadIn(BaseModel):
    """What the website form (or another source) submits."""

    name: str = Field(min_length=1, max_length=120)
    email: EmailStr
    phone: str | None = Field(default=None, max_length=40)
    company: str | None = Field(default=None, max_length=160)
    website: str | None = Field(default=None, max_length=300)
    job_title: str | None = Field(default=None, max_length=120)
    company_size: str | None = Field(default=None, max_length=40)
    budget: str | None = Field(default=None, max_length=60)
    timeline: str | None = Field(default=None, max_length=60)
    message: str = Field(min_length=1, max_length=4000)
    # Honeypot: hidden in the form, bots fill it in. Real users leave it empty.
    fax: str | None = Field(default=None, max_length=200)

    @field_validator("name", "phone", "company", "website", "job_title", "company_size",
                     "budget", "timeline", "message", mode="before")
    @classmethod
    def strip(cls, v):
        if isinstance(v, str):
            v = v.strip()
            return v or None
        return v


class Qualification(BaseModel):
    """Structured output the LLM must return."""

    score: int = Field(description="0-100 lead score against the ideal customer profile")
    intent: Literal["high", "medium", "low"]
    is_spam: bool
    fit_summary: str
    reasons: list[str]
    red_flags: list[str]
    industry: str
    estimated_company_size: str
    use_case: str
    budget_signal: Literal["clear", "vague", "none"]
    urgency: Literal["immediate", "this_quarter", "later", "unknown"]
    email_subject: str
    email_body: str

    @field_validator("score")
    @classmethod
    def clamp(cls, v: int) -> int:
        return max(0, min(100, v))


# JSON schema sent to Claude's structured outputs (no numeric min/max: clamped client-side).
QUALIFICATION_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "score": {"type": "integer", "description": "0-100 lead score against the ideal customer profile"},
        "intent": {"type": "string", "enum": ["high", "medium", "low"]},
        "is_spam": {"type": "boolean"},
        "fit_summary": {"type": "string", "description": "2-3 sentences for the sales team"},
        "reasons": {"type": "array", "items": {"type": "string"}},
        "red_flags": {"type": "array", "items": {"type": "string"}},
        "industry": {"type": "string"},
        "estimated_company_size": {"type": "string"},
        "use_case": {"type": "string", "description": "What they want automated, in one sentence"},
        "budget_signal": {"type": "string", "enum": ["clear", "vague", "none"]},
        "urgency": {"type": "string", "enum": ["immediate", "this_quarter", "later", "unknown"]},
        "email_subject": {"type": "string"},
        "email_body": {"type": "string", "description": "Plain-text email body, no greeting placeholders, no signature, no links"},
    },
    "required": [
        "score", "intent", "is_spam", "fit_summary", "reasons", "red_flags", "industry",
        "estimated_company_size", "use_case", "budget_signal", "urgency", "email_subject", "email_body",
    ],
    "additionalProperties": False,
}
