"""Integration contracts. The core graph depends ONLY on these protocols.

Concrete adapters (Google Calendar / clinic PMS / WhatsApp Business API / Stripe /
IMAP / vector KB) implement them and are injected per tenant. Real provider APIs
are bound in the adapters — deliberately not invented in the core (HARD rule #3,
and the "ground, never invent" principle).
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from .state import ProposedSlot


@runtime_checkable
class CalendarAdapter(Protocol):
    def get_availability(self, *, service: str | None, doctor: str | None,
                         from_iso: str, to_iso: str) -> list[ProposedSlot]: ...
    def reserve_slot(self, slot: ProposedSlot, *, patient_contact: str,
                     idempotency_key: str) -> str: ...      # returns appointment_id
    def cancel(self, appointment_id: str) -> None: ...
    def list_upcoming(self, *, within_hours: int) -> list[dict]: ...


@runtime_checkable
class MessagingAdapter(Protocol):
    def send(self, *, contact: str, text: str, language: str,
             idempotency_key: str) -> None: ...


@runtime_checkable
class PaymentsAdapter(Protocol):
    def get_refund_status(self, *, patient_contact: str) -> dict: ...   # status + eta
    def get_invoice(self, *, appointment_id: str) -> dict: ...


@runtime_checkable
class KnowledgeBase(Protocol):
    # Returns grounded snippets with citations; empty list → out-of-KB → escalate.
    def search(self, query: str, *, namespace: str, k: int = 5) -> list[dict]: ...


@runtime_checkable
class PatientDirectory(Protocol):
    def lookup(self, *, contact: str) -> dict | None: ...
    def create(self, *, contact: str, display_name: str | None) -> str: ...


@runtime_checkable
class SlotLock(Protocol):
    # Tenant-scoped mutual exclusion (Redis SETNX). Context-manager semantics.
    def acquire(self, key: str, *, ttl_s: int = 30) -> bool: ...
    def release(self, key: str) -> None: ...


@runtime_checkable
class AuditSink(Protocol):
    def write(self, *, tenant_id: str, conversation_id: str,
              node: str, detail: str) -> None: ...


class Resources(Protocol):
    """Bundle of a single tenant's bound adapters, injected into every node."""
    calendar: CalendarAdapter
    messaging: MessagingAdapter
    payments: PaymentsAdapter
    kb: KnowledgeBase
    directory: PatientDirectory
    locks: SlotLock
    audit: AuditSink
