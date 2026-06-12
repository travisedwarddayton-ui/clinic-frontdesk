# AI Front Desk for Clinics — Low-Level Engineering Plan

**The reusable asset.** One multi-tenant LangGraph that becomes the *front door* of any
small/mid clinic. Built once, configured per clinic, sold as a $15K deployment. This
document is the engineering design *and* the script the demo video narrates — each node
solves a real, quoted complaint.

---

## 1. Premise (grounded in 78 real Turó Park negative reviews)

~2 in 3 negative reviews are **operational, not clinical**. They cluster into five pains,
all living in the patient-intake layer:

| # | Pain cluster | Evidence (verbatim) | Node that kills it |
|---|--------------|---------------------|--------------------|
| 1 | **Booking fails** — phantom / triple-booked / lost slots | *"they booked the same time with 3 people"* | `book_appointment` + `booking_conflict_gate` |
| 2 | **Messages ignored** — WhatsApp/email seen, no reply, not in English | *"they would see the messages each time and not reply"* | `ingest` (omnichannel) + `compose_reply` (localized) |
| 3 | **No-shows & wait confusion** | *"wait at least 30 mins!!! and I never heard an apology"* | `reminder` flow |
| 4 | **Refund black hole** | *"12 emails… the refund never arrives"* | `refund_status` |
| 5 | **Surprise billing / no quotes** | *"€30 for treatment options I never consented to"* | `billing_quote` + `answer_info` (price transparency) |

The doctors are praised. **The front door is what leaks patients.** Plug the leak →
onboarding (inquiry → booked → confirmed → shown) genuinely can double, because the lost
patients already exist.

---

## 2. Design principles (the 8 HARD rules, mapped)

| Rule | How this design satisfies it |
|------|------------------------------|
| 1. Idempotency | Every node keyed on `(tenant_id, message_id)`; booking + delivery are idempotent (replaying a message never double-books, double-charges, or double-sends). |
| 2. Scale to 10k | Pure nodes + external state; webhook→queue→worker; Postgres checkpointer; Redis slot-locks. Horizontal workers, no in-process state. |
| 3. Modularity | Capabilities are independent sub-flows behind a router; integrations behind `Protocol` adapters. |
| 4. LangGraph-first | The whole reception is one `StateGraph` with real gates/branches, not a script. |
| 5. No bandaids | Low intent confidence / out-of-KB / clinical → **escalate to human with context**, never guess or fabricate. |
| 6. Security / isolation | Per-tenant secrets in vault, per-tenant data partition, `thread_id = tenant:conversation`, PII minimization, full audit log. |
| 7. Operationalisation | Each run emits funnel + latency metrics → the onboarding dashboard that *is* the CAN→DID proof. |
| 8. Microservice | Deployed as a service: channel webhooks in, adapters out, stateless, independently scalable. |

---

## 3. State model (`state.py`)

`FrontDeskState` (Pydantic) is the conversation working-memory; `TenantConfig` is the
per-clinic configuration that makes the graph reusable. See `src/frontdesk/state.py` and
`config.py` for the typed definitions. Key fields:

- `tenant_id`, `conversation_id`, `channel`, `message_id` — routing + idempotency keys
- `language` — detected once, governs every outbound reply
- `patient` — matched directory record or `new`, with consent flag (GDPR)
- `intent`, `intent_confidence` — router output (structured, not freeform)
- `proposed_slots`, `action` — capability working state + the resolved action
- `draft_reply`, `needs_human`, `escalation_summary` — output + handoff
- `status` — `open | resolved | escalated`
- `audit` — append-only event list

---

## 4. The inbound graph (one message → resolution)

```
                          (webhook → queue → worker invokes graph)
START
  │
  ▼
ingest_normalize        # canonical message from WhatsApp/email/web; dedup on message_id (idempotent)
  ▼
detect_language         # EN/FR/ES/CA…; set state.language for all replies
  ▼
identify_patient        # match phone/email → directory; new vs returning; consent check
  ▼
classify_intent ───────────────────────────────────────────────► [intent_confidence_gate]
  │                                                                   │ low conf
  │ BOOK   RESCHEDULE/CANCEL   INFO   REFUND_STATUS   BILLING          ▼
  ▼          ▼                 ▼        ▼              ▼            clarify_or_escalate
book_appt  manage_appt    answer_info refund_status billing_quote
  │            │              │           │             │
  │   [booking_conflict_gate] │   [groundedness_gate]   │
  │   atomic slot reserve     │   answer only from KB   │
  └────────────┴──────────────┴───────────┴─────────────┘
                          ▼
                    safety_gate          # clinical/medical/complaint/legal → human, never advise
                          ▼
                    compose_reply         # localized, on-brand, includes action result
                          ▼
                    deliver               # send via channel; idempotent on (message_id, attempt)
                          ▼
                    persist_audit         # checkpoint, write audit + metrics, update directory
                          ▼
                         END   (or → human_escalation terminal with escalation_summary)
```

### Node specs (genuine decomposition — each is generate→check, not a bare LLM call)

- **ingest_normalize** — adapter-specific payload → canonical `InboundMessage`. Dedup: if
  `(tenant_id, message_id)` already terminal in checkpointer, short-circuit. *No bandaid:
  unknown channel → escalate, don't drop.*
- **detect_language** — fast classifier; tie-break to tenant default. Stored once.
- **identify_patient** — `PatientDirectory.lookup`. New patient → minimal-data capture +
  consent gate (GDPR lawful basis recorded in audit).
- **classify_intent** — structured output → `Intent` enum + entities (service, doctor,
  date prefs) + `intent_confidence`. **Gate:** `confidence < τ` → `clarify_or_escalate`.
- **book_appointment** — `Calendar.get_availability` → propose slots in patient language →
  on confirm, **`booking_conflict_gate`**: acquire `SlotLock` (Redis SETNX, tenant-scoped),
  re-check availability inside the lock, `Calendar.reserve_slot`, release. This is the
  single fix for the #1 pain (no phantom/triple-booked slots). Idempotent: same message_id
  never creates two appointments.
- **manage_appointment** — reschedule/cancel against existing appt; apply cancellation
  policy from `TenantConfig.business_rules`.
- **answer_info** — RAG over the clinic KB (hours, services, **prices**, insurance).
  **`groundedness_gate`**: answer only from retrieved snippets with citations; not in KB →
  escalate. Price transparency here pre-empts pain #5.
- **refund_status** — `Payments.get_refund_status` → real status + ETA. Kills the
  "12 emails, no reply" black hole by *answering automatically*.
- **billing_quote** — itemized quote *before* the appointment from KB pricing; explicit
  consent capture for add-ons → kills surprise-charge complaints.
- **safety_gate** — clinical questions, medical advice, complaints, legal, or anything
  out of scope → set `needs_human`, build `escalation_summary`, route to handoff.
  **Hard refusal: never give medical advice.**
- **compose_reply** — localized, on-brand (tone from `TenantConfig.brand_voice`), states
  what was done. **deliver** — `Messaging.send`, idempotent.
- **persist_audit** — checkpoint; append audit; emit metrics; update directory.

---

## 5. The reminder flow (separate entry point, scheduled)

```
START → load_upcoming(tenant)        # appointments in the next confirm/remind windows
      → for each: compose_reminder   # localized; T-24h confirm, T-2h reminder
      → deliver                      # idempotent on (appointment_id, window)
      → mark_sent → END
```
Cuts no-shows and the "I waited and nobody told me" confusion (pain #3). Triggered by a
cron tick per tenant; idempotent so re-runs never double-message.

---

## 6. Multi-tenancy = the reusable asset

The graph is **stateless about the clinic**. Everything clinic-specific is `TenantConfig`,
loaded by `tenant_id` and bound to adapters at invocation:

- calendar/PMS creds, KB (services/prices/hours/insurance), enabled channels, languages,
  brand voice, escalation contacts, business rules (booking window, cancellation policy).

**Selling clinic #2 = a new config row + bound adapters, not new code.** Build-once,
sell-many. `$15K` buys the configured deployment + onboarding; a recurring slice covers the
running agent (→ MRR, the compounding model).

---

## 7. Integration interfaces (`interfaces.py` — `Protocol`s, bound per tenant)

`CalendarAdapter`, `MessagingAdapter`, `PaymentsAdapter`, `KnowledgeBase`,
`PatientDirectory`, `SlotLock`, `AuditSink`. The core graph depends only on these
protocols; concrete adapters (Google Calendar / clinic PMS / WhatsApp Business API / Stripe
/ IMAP) are written per integration and injected. **This is where real provider APIs get
bound — deliberately not invented here.**

---

## 8. Persistence · scale · security · ops

- **Persistence:** LangGraph checkpointer on Postgres; `thread_id = f"{tenant_id}:{conversation_id}"` → resumable, tenant-isolated.
- **Scale:** webhook → queue (per-tenant partition) → stateless workers; Redis for slot locks; target 10k concurrent conversations via horizontal workers.
- **Security:** secrets per tenant in vault; data partitioned by tenant; PII minimized + audited; no cross-tenant read path.
- **Ops / the proof metrics:** every run emits `intent`, `action`, `deflected_from_human`, `escalated`, `latency_ms`. Aggregated into the **onboarding funnel**: `inquiries → booked → confirmed → shown`. Before (leaking) vs after (captured) = the literal "CAN double → DID double" evidence.

---

## 9. Node → review → video-scene map (the artifact narrates itself)

| Scene | Node shown | Their words on screen | Narration beat |
|-------|-----------|------------------------|----------------|
| 1 | `ingest` + `detect_language` | *"website does not work in English… can't book"* | "Every message, any language, answered in seconds." |
| 2 | `book_appointment` + conflict gate | *"booked the same time with 3 people"* | "Real slots. No more phantom appointments." |
| 3 | `reminder` | *"waited 30 mins, never an apology"* | "Confirmations and reminders, automatically." |
| 4 | `refund_status` | *"12 emails, no refund"* | "Refund status answered instantly — no black hole." |
| 5 | `billing_quote` | *"€30 I never consented to"* | "Every price up front. No surprises." |
| 6 | `safety_gate` | (doctors praised) | "Clinical questions go straight to your team. The AI knows its limits." |

---

## 10. Build sequence

1. **Core graph + state** (this repo scaffold) — reusable, tenant-agnostic. ← *start here*
2. **One adapter set** to make it live for Turó Park (their calendar/PMS + WhatsApp + KB).
3. **Metrics + onboarding dashboard** — produces the case-study numbers.
4. **Demo render** — the graph viz drives the "CAN double their onboarding" video.

**Open integration questions (block step 2, not step 1):** which booking system does the
pilot clinic use (Google Calendar / Doctoralia / other PMS)? WhatsApp Business API access?
Payment processor for refund-status reads? These bind real APIs — to be confirmed, not
assumed.
