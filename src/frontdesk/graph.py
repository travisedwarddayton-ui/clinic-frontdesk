"""Graph wiring. The reception is one StateGraph with real gates and branches.

`build_frontdesk_graph(cfg, deps)` binds a tenant's config + adapters into the
nodes (via closures) and compiles with a checkpointer so conversations are
resumable and tenant-isolated (thread_id = f"{tenant_id}:{conversation_id}").
"""

from __future__ import annotations

from functools import partial

from langgraph.graph import END, START, StateGraph

from . import nodes
from .config import TenantConfig
from .interfaces import Resources
from .state import FrontDeskState

# capability + plumbing nodes that take (state, cfg, deps)
_BOUND = [
    "ingest_normalize", "detect_language", "identify_patient", "classify_intent",
    "book_appointment", "manage_appointment", "answer_info", "refund_status",
    "billing_quote", "safety_gate", "clarify_or_escalate", "compose_reply",
    "deliver", "persist_audit", "human_escalation",
]


def build_frontdesk_graph(cfg: TenantConfig, deps: Resources, checkpointer=None):
    g = StateGraph(FrontDeskState)

    for name in _BOUND:
        g.add_node(name, partial(getattr(nodes, name), cfg=cfg, deps=deps))

    # understanding (linear)
    g.add_edge(START, "ingest_normalize")
    g.add_edge("ingest_normalize", "detect_language")
    g.add_edge("detect_language", "identify_patient")
    g.add_edge("identify_patient", "classify_intent")

    # intent router (confidence gate inside route_intent)
    g.add_conditional_edges("classify_intent", nodes.route_intent, {
        "book_appointment": "book_appointment",
        "manage_appointment": "manage_appointment",
        "answer_info": "answer_info",
        "refund_status": "refund_status",
        "billing_quote": "billing_quote",
        "safety_gate": "safety_gate",
        "clarify_or_escalate": "clarify_or_escalate",
        "compose_reply": "compose_reply",
    })

    # capabilities converge on the safety gate
    for cap in ["book_appointment", "manage_appointment", "answer_info",
                "refund_status", "billing_quote"]:
        g.add_edge(cap, "safety_gate")

    # safety gate → human handoff or reply
    g.add_conditional_edges("safety_gate", nodes.route_after_safety, {
        "human_escalation": "human_escalation",
        "compose_reply": "compose_reply",
    })

    g.add_edge("clarify_or_escalate", "compose_reply")
    g.add_edge("compose_reply", "deliver")
    g.add_edge("deliver", "persist_audit")
    g.add_edge("persist_audit", END)
    g.add_edge("human_escalation", "persist_audit")

    return g.compile(checkpointer=checkpointer)
