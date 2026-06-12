"""Per-clinic configuration — the seam that makes one graph serve every clinic.

Selling clinic #2 is a new TenantConfig + bound adapters, NOT new code.
Secrets are referenced by vault key, never inlined (HARD rule #6).
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from .state import Channel


class BusinessRules(BaseModel):
    booking_horizon_days: int = 60
    min_notice_hours: int = 2
    cancellation_policy: str = "Free cancellation up to 24h before the appointment."
    confirm_window_hours: int = 24       # send confirmation T-24h
    remind_window_hours: int = 2         # send reminder T-2h


class TenantConfig(BaseModel):
    tenant_id: str
    clinic_name: str
    languages: list[str] = Field(default_factory=lambda: ["en", "fr", "es", "ca"])
    default_language: str = "en"
    channels: list[Channel] = Field(default_factory=lambda: [Channel.whatsapp, Channel.email])
    brand_voice: str = "Warm, concise, professional. Never clinical advice."
    escalation_contacts: list[str] = Field(default_factory=list)
    business_rules: BusinessRules = Field(default_factory=BusinessRules)

    # --- adapter binding: vault keys, resolved at deploy, never raw secrets ---
    calendar_secret_ref: str = ""        # e.g. "vault://clinic/turopark/calendar"
    messaging_secret_ref: str = ""
    payments_secret_ref: str = ""
    kb_namespace: str = ""               # KB partition for this clinic's docs

    intent_confidence_threshold: float = 0.6   # below → clarify/escalate, never guess
