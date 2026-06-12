"""Conversation working-memory for the Front Desk graph.

The state is per-conversation and tenant-agnostic — everything clinic-specific
lives in `config.TenantConfig`. Keep nodes pure: read state, return a partial
update dict. No node holds process-local state (HARD rule #2: scale to 10k).
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field


class Channel(str, Enum):
    whatsapp = "whatsapp"
    email = "email"
    web = "web"


class Intent(str, Enum):
    book = "book"
    manage = "manage"          # reschedule / cancel
    info = "info"              # hours / services / prices / insurance
    refund_status = "refund_status"
    billing = "billing"
    smalltalk = "smalltalk"
    escalate = "escalate"      # complaint / clinical / out-of-scope


class Patient(BaseModel):
    directory_id: str | None = None      # matched PMS record, else None == new
    display_name: str | None = None
    contact: str = ""                    # phone (whatsapp) or email
    is_new: bool = True
    consent_recorded: bool = False       # GDPR lawful-basis captured this conversation


class ProposedSlot(BaseModel):
    start_iso: str
    end_iso: str
    doctor: str | None = None
    service: str | None = None


class AuditEvent(BaseModel):
    node: str
    detail: str
    at_iso: str | None = None            # stamped by AuditSink (no Date.now in pure nodes)


class FrontDeskState(BaseModel):
    # --- routing + idempotency keys ---
    tenant_id: str
    conversation_id: str
    message_id: str
    channel: Channel

    # --- conversation ---
    inbound_text: str = ""
    history: list[dict[str, str]] = Field(default_factory=list)
    language: str | None = None          # ISO 639-1, detected once

    # --- understanding ---
    patient: Patient = Field(default_factory=Patient)
    intent: Intent | None = None
    intent_confidence: float = 0.0
    entities: dict[str, Any] = Field(default_factory=dict)

    # --- capability working state ---
    proposed_slots: list[ProposedSlot] = Field(default_factory=list)
    action: dict[str, Any] = Field(default_factory=dict)   # the resolved action + result

    # --- output / handoff ---
    draft_reply: str = ""
    needs_human: bool = False
    escalation_summary: str = ""

    status: Literal["open", "resolved", "escalated"] = "open"
    audit: list[AuditEvent] = Field(default_factory=list)
