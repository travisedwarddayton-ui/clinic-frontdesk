# clinic-frontdesk

**A multilingual AI Front Desk for clinics — built once, sold per clinic.**

The reusable asset behind the *"How [Clinic] CAN double their onboarding"* play.
One multi-tenant LangGraph handles patient intake — booking, multilingual messaging,
reminders, refund status, billing transparency — closing the five operational leaks that
small/mid clinics lose patients through.

- **Why these five problems:** diagnosed from 78 real negative reviews of Turó Park
  (Barcelona). ~2 in 3 complaints are operational (front desk), not clinical.
- **Why a LangGraph:** it's the low-level engineering plan *and* the demo artifact — each
  node solves a quoted complaint, so the architecture diagram is the video storyboard.
- **Why reusable:** the graph is tenant-agnostic; a new clinic = a new `TenantConfig` +
  bound adapters, not new code. Build once, sell many ($15K configured deployment + MRR).

## Read first
- **`ENGINEERING_PLAN.md`** — the low-level design: state, nodes, gates, multi-tenancy,
  scale/security/ops, and the node→review→video-scene map.

## Layout
```
src/frontdesk/
  state.py        # FrontDeskState — conversation working memory (tenant-agnostic)
  config.py       # TenantConfig — the per-clinic seam (the reuse mechanism)
  interfaces.py   # Protocol adapters: calendar, messaging, payments, KB, directory, locks
  nodes.py        # nodes (generate→check) + routers (the gates)
  graph.py        # StateGraph wiring + checkpointer
```

## Status
Core graph + state + contracts scaffolded. Node bodies needing a real provider/model
raise `NotImplementedError` by design — the control flow and gates are the deliverable;
adapters (Google Calendar / clinic PMS / WhatsApp Business API / Stripe / KB) and the
local-model bindings come next, per pilot clinic.
