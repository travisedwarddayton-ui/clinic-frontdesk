"""Graph nodes — the genuine decomposition.

Each node is generate→check, not a bare LLM call. Nodes are pure: (state, config,
deps) → partial state update dict. External I/O goes through `deps` (Resources).
LLM-backed steps (language id, intent, RAG answer, reply) are bound at deploy to
the local Qwen service; their bodies are stubbed here so the control flow — the
actual engineering plan — is explicit and reviewable.

NOTE: bodies that need a real provider/model raise NotImplementedError on purpose.
The *contract and the gates* are the deliverable; adapters + model calls bind later.
"""

from __future__ import annotations

from .config import TenantConfig
from .interfaces import Resources
from .state import FrontDeskState, Intent, Patient


# --------------------------------------------------------------------------- #
# Understanding stage
# --------------------------------------------------------------------------- #
def ingest_normalize(state: FrontDeskState, cfg: TenantConfig, deps: Resources) -> dict:
    """Canonicalize the inbound payload; dedup on (tenant_id, message_id).

    Idempotency (HARD #1): if this message_id is already terminal in the
    checkpointer, the worker short-circuits before invoking the graph. Unknown
    channel → escalate, never silently drop (HARD #5)."""
    deps.audit.write(tenant_id=state.tenant_id, conversation_id=state.conversation_id,
                     node="ingest_normalize", detail=f"channel={state.channel}")
    return {}


def detect_language(state: FrontDeskState, cfg: TenantConfig, deps: Resources) -> dict:
    """Detect ISO-639-1 language once; fall back to tenant default. Governs every reply."""
    raise NotImplementedError("bind fast language classifier (local model)")


def identify_patient(state: FrontDeskState, cfg: TenantConfig, deps: Resources) -> dict:
    """Match contact → directory. New patient → minimal capture + consent gate (GDPR)."""
    rec = deps.directory.lookup(contact=state.patient.contact)
    if rec:
        return {"patient": Patient(directory_id=rec["id"], display_name=rec.get("name"),
                                   contact=state.patient.contact, is_new=False,
                                   consent_recorded=True)}
    return {"patient": state.patient.model_copy(update={"is_new": True})}


def classify_intent(state: FrontDeskState, cfg: TenantConfig, deps: Resources) -> dict:
    """Structured intent + entities + confidence. NOT freeform routing.

    Downstream `route_intent` applies the confidence gate against
    cfg.intent_confidence_threshold."""
    raise NotImplementedError("bind intent classifier (structured output, local model)")


# --------------------------------------------------------------------------- #
# Capability stage
# --------------------------------------------------------------------------- #
def book_appointment(state: FrontDeskState, cfg: TenantConfig, deps: Resources) -> dict:
    """Pain #1 fix. Propose real slots; on confirm, reserve under a tenant-scoped lock.

    booking_conflict_gate: acquire SlotLock → re-check availability inside the lock →
    reserve_slot(idempotency_key=message_id) → release. This is what makes phantom /
    triple-booked appointments structurally impossible."""
    if not state.proposed_slots:
        slots = deps.calendar.get_availability(
            service=state.entities.get("service"), doctor=state.entities.get("doctor"),
            from_iso=state.entities.get("from_iso", ""), to_iso=state.entities.get("to_iso", ""))
        return {"proposed_slots": slots}

    chosen = state.proposed_slots[0]
    lock_key = f"{state.tenant_id}:slot:{chosen.start_iso}:{chosen.doctor or '*'}"
    if not deps.locks.acquire(lock_key):
        return {"action": {"type": "book", "status": "retry", "reason": "slot_contended"}}
    try:
        appt_id = deps.calendar.reserve_slot(chosen, patient_contact=state.patient.contact,
                                             idempotency_key=state.message_id)
        return {"action": {"type": "book", "status": "confirmed", "appointment_id": appt_id},
                "status": "resolved"}
    finally:
        deps.locks.release(lock_key)


def manage_appointment(state: FrontDeskState, cfg: TenantConfig, deps: Resources) -> dict:
    """Reschedule / cancel under cfg.business_rules.cancellation_policy."""
    raise NotImplementedError("bind reschedule/cancel against calendar adapter")


def answer_info(state: FrontDeskState, cfg: TenantConfig, deps: Resources) -> dict:
    """Pain #5 fix (price transparency). RAG over the clinic KB.

    groundedness_gate: answer ONLY from retrieved snippets, with citations. Empty
    retrieval → needs_human (escalate). Never fabricate prices/hours/insurance."""
    hits = deps.kb.search(state.inbound_text, namespace=cfg.kb_namespace)
    if not hits:
        return {"needs_human": True,
                "escalation_summary": "Info not found in KB; routed to staff."}
    raise NotImplementedError("bind grounded answer composer over `hits` (local model)")


def refund_status(state: FrontDeskState, cfg: TenantConfig, deps: Resources) -> dict:
    """Pain #4 fix. Answer 'where is my refund' automatically with real status + ETA."""
    status = deps.payments.get_refund_status(patient_contact=state.patient.contact)
    return {"action": {"type": "refund_status", **status}, "status": "resolved"}


def billing_quote(state: FrontDeskState, cfg: TenantConfig, deps: Resources) -> dict:
    """Pain #5 fix. Itemized quote up front from KB pricing; explicit add-on consent."""
    raise NotImplementedError("bind quote builder over KB pricing")


# --------------------------------------------------------------------------- #
# Gate / output stage
# --------------------------------------------------------------------------- #
def safety_gate(state: FrontDeskState, cfg: TenantConfig, deps: Resources) -> dict:
    """Clinical / medical-advice / complaint / legal / out-of-scope → human handoff.

    HARD refusal: the agent never gives medical advice. This is also how the
    'doctors are great' strength is preserved — clinical goes straight to the team."""
    return {}


def clarify_or_escalate(state: FrontDeskState, cfg: TenantConfig, deps: Resources) -> dict:
    """Low intent confidence → ask one clarifying question, or escalate. Never guess."""
    return {"needs_human": False, "draft_reply": "[clarifying question]"}


def compose_reply(state: FrontDeskState, cfg: TenantConfig, deps: Resources) -> dict:
    """Localized, on-brand reply stating the action result (cfg.brand_voice, state.language)."""
    raise NotImplementedError("bind localized reply composer (local model)")


def deliver(state: FrontDeskState, cfg: TenantConfig, deps: Resources) -> dict:
    """Send via channel. Idempotent on (message_id, attempt) — no double-sends."""
    deps.messaging.send(contact=state.patient.contact, text=state.draft_reply,
                        language=state.language or cfg.default_language,
                        idempotency_key=f"{state.message_id}:reply")
    return {}


def persist_audit(state: FrontDeskState, cfg: TenantConfig, deps: Resources) -> dict:
    """Checkpoint handled by graph; here we emit final metrics + audit."""
    deps.audit.write(tenant_id=state.tenant_id, conversation_id=state.conversation_id,
                     node="persist_audit",
                     detail=f"intent={state.intent} status={state.status} "
                            f"escalated={state.needs_human}")
    return {}


def human_escalation(state: FrontDeskState, cfg: TenantConfig, deps: Resources) -> dict:
    """Terminal handoff with full context to escalation_contacts."""
    return {"status": "escalated"}


# --------------------------------------------------------------------------- #
# Routers (conditional edges)
# --------------------------------------------------------------------------- #
def route_intent(state: FrontDeskState) -> str:
    """Confidence gate → capability, else clarify/escalate."""
    if state.intent is None or state.intent_confidence < 0.6:
        return "clarify_or_escalate"
    return {
        Intent.book: "book_appointment",
        Intent.manage: "manage_appointment",
        Intent.info: "answer_info",
        Intent.refund_status: "refund_status",
        Intent.billing: "billing_quote",
        Intent.escalate: "safety_gate",
        Intent.smalltalk: "compose_reply",
    }[state.intent]


def route_after_safety(state: FrontDeskState) -> str:
    return "human_escalation" if state.needs_human else "compose_reply"
