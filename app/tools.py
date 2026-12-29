"""Tools for the maintenance planner. Plain Python; the workflow, REST API and MCP server all use them.

Side effects live here only: step tasks (Lambda stand-in), approval records (Systems Manager stand-in),
crew notices (SNS stand-in), plan state (DynamoDB stand-in) and the audit events.
Rule: a switching action (or its compensation) never runs unless the plan version has a recorded approval.
"""

from __future__ import annotations

import re
from typing import Any, Callable

from app.store import Store

EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
FaultHook = Callable[[str, str, int], None]  # (plan_id, action, attempt): raise to inject a failure


class ApprovalRequired(PermissionError):
    pass


def mask_sensitive(text: str) -> str:
    return EMAIL_RE.sub("[contact masked]", text)


# --- work orders, plans and state ---

def get_work_order(store: Store, work_order_id: str) -> dict[str, Any] | None:
    return store.get("work_order", work_order_id)


def list_work_orders(store: Store) -> list[dict[str, Any]]:
    return store.list("work_order")


def get_plan(store: Store, plan_id: str) -> dict[str, Any] | None:
    return store.get("plan", plan_id)


def save_plan(store: Store, plan: dict[str, Any]) -> dict[str, Any]:
    return store.put("plan", plan)


def log_event(store: Store, plan_id: str, message: str, now: float) -> dict[str, Any]:
    return store.put("plan_event", {"plan_id": plan_id, "message": mask_sensitive(message), "at": now})


def plan_events(store: Store, plan_id: str) -> list[dict[str, Any]]:
    return sorted([e for e in store.list("plan_event") if e["plan_id"] == plan_id], key=lambda e: e["at"])


# --- approvals (human gate for switching) ---

def approve_plan(store: Store, plan_id: str, supervisor_id: str, now: float) -> dict[str, Any]:
    """Record that a named supervisor approved the current version of the plan's switching steps."""
    if store.get("supervisor", supervisor_id) is None:
        raise PermissionError("unknown supervisor")
    plan = store.get("plan", plan_id)
    if plan is None:
        raise KeyError("plan not found")
    if is_approved(store, plan):
        raise ValueError("this plan version is already approved")
    approval = store.put("approval", {"plan_id": plan_id, "version": plan["version"],
                                      "approver_id": supervisor_id, "approved_at": now})
    log_event(store, plan_id, f"version {plan['version']} approved by {supervisor_id}", now)
    return approval


def is_approved(store: Store, plan: dict[str, Any]) -> bool:
    return any(a["plan_id"] == plan["id"] and a["version"] == plan["version"] for a in store.list("approval"))


# --- step tasks (Lambda stand-in) and crew notices (SNS stand-in) ---

def run_action(store: Store, plan: dict[str, Any], action: str, action_kind: str, attempt: int,
               fault: FaultHook | None, compensation: bool = False) -> bool:
    """Run one action. Returns False if it already succeeded for this plan version (idempotent skip)."""
    done_key = f"{'comp' if compensation else 'step'}:{action}"
    already = [e for e in store.list("execution") if e["plan_id"] == plan["id"] and e["version"] == plan["version"]
               and e["key"] == done_key and e["status"] == "ok"]
    if already:
        return False
    if action_kind == "switching" and not is_approved(store, plan):
        raise ApprovalRequired(f"{action} is a switching action and has no recorded approval")
    if fault is not None:  # compensations are reported to the fault hook under a distinct name
        fault(plan["id"], f"compensate:{action}" if compensation else action, attempt)
    store.put("execution", {"plan_id": plan["id"], "version": plan["version"], "key": done_key, "action": action,
                            "action_kind": action_kind, "status": "ok", "attempt": attempt})
    return True


def notify_crew(store: Store, plan: dict[str, Any], stage: str, now: float) -> dict[str, Any]:
    order = store.get("work_order", plan["work_order_id"]) or {"crew": "unknown"}
    crew = store.get("crew", order["crew"]) or {"name": "unknown crew", "contact": "none"}
    return store.put("notice", {"plan_id": plan["id"], "crew": crew["name"], "stage": stage,
                                "message": mask_sensitive(f"{plan['work_order_id']} v{plan['version']}: {stage}"),
                                "at": now})


def notices(store: Store, plan_id: str) -> list[dict[str, Any]]:
    return sorted([n for n in store.list("notice") if n["plan_id"] == plan_id], key=lambda n: n["at"])


def executions(store: Store, plan_id: str) -> list[dict[str, Any]]:
    return [e for e in store.list("execution") if e["plan_id"] == plan_id]
