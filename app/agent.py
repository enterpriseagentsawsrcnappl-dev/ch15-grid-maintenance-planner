"""Grid maintenance planner: a LangGraph workflow with a human approval gate and saga compensation.

Graph:  next_step -> execute -> next_step ...   (a switching step pauses the graph until a supervisor approves)
        execute fails -> compensate (undo completed steps in reverse) -> replan (revised version, new approval)

- The planner proposes steps from a template and every step is checked against ACTIONS.
- Each step is a workflow task with bounded retries for timeouts; other failures are not retried.
- Plan state is written after every transition, so the plan can be inspected at any time and resumed after
  a worker is lost: a step left in `running` is run again, and a step that already succeeded is not.
- Switching steps and their compensations run only under an approval recorded for the plan version.
"""

from __future__ import annotations

import time
import uuid
from typing import Any, Callable, TypedDict

from langgraph.graph import END, StateGraph

from app.config import Settings
from app.llm import ACTIONS, PlannerModel, make_step
from app.store import Store
from app.tools import (
    FaultHook, get_plan, get_work_order, is_approved, log_event, notify_crew, run_action,
    save_plan,
)


class PlanState(TypedDict):
    plan_id: str
    route: str


class MaintenancePlanner:
    def __init__(self, store: Store, model: PlannerModel, settings: Settings,
                 fault: FaultHook | None = None, clock: Callable[[], float] = time.time) -> None:
        self._store = store
        self._model = model
        self._settings = settings
        self._fault = fault
        self._clock = clock
        self._graph = self._build()

    # --- public API used by the REST layer, the MCP layer and the tests ---

    def create_plan(self, work_order_id: str) -> dict[str, Any]:
        order = get_work_order(self._store, work_order_id)
        if order is None:
            raise KeyError("work order not found")
        now = self._clock()
        plan = save_plan(self._store, {"id": str(uuid.uuid4()), "work_order_id": work_order_id, "kind": order["kind"],
                                       "version": 1, "status": "planned", "steps": self._model.propose(order["kind"]),
                                       "last_failure": None, "created": now})
        log_event(self._store, plan["id"], f"plan v1 proposed for {work_order_id} ({len(plan['steps'])} steps)", now)
        return plan

    def run(self, plan_id: str) -> dict[str, Any]:
        """Run or resume the plan. Stops at completion, at a switching step awaiting approval, or after a replan."""
        if get_plan(self._store, plan_id) is None:
            raise KeyError("plan not found")
        self._graph.invoke({"plan_id": plan_id, "route": ""})
        return get_plan(self._store, plan_id)  # type: ignore[return-value]

    # --- graph ---

    def _build(self):
        builder = StateGraph(PlanState)
        builder.add_node("next_step", self._next_step)
        builder.add_node("execute", self._execute)
        builder.add_node("compensate", self._compensate)
        builder.add_node("replan", self._replan)
        builder.set_entry_point("next_step")
        builder.add_conditional_edges("next_step", lambda s: s["route"], {"execute": "execute", "stop": END})
        builder.add_conditional_edges("execute", lambda s: s["route"], {"next": "next_step", "failed": "compensate"})
        builder.add_conditional_edges("compensate", lambda s: s["route"], {"ok": "replan", "halt": END})
        builder.add_edge("replan", END)
        return builder.compile()

    def _load(self, plan_id: str) -> dict[str, Any]:
        plan = get_plan(self._store, plan_id)
        assert plan is not None
        return plan

    @staticmethod
    def _current(plan: dict[str, Any]) -> dict[str, Any] | None:
        return next((s for s in plan["steps"] if s["status"] in ("pending", "running")), None)

    def _next_step(self, state: PlanState) -> dict[str, Any]:
        plan = self._load(state["plan_id"])
        step = self._current(plan)
        if step is None:
            plan["status"] = "completed"
            save_plan(self._store, plan)
            log_event(self._store, plan["id"], "plan completed", self._clock())
            notify_crew(self._store, plan, "plan completed", self._clock())
            return {"route": "stop"}
        if step["kind"] == "switching" and not is_approved(self._store, plan):
            plan["status"] = "awaiting_approval"
            save_plan(self._store, plan)
            log_event(self._store, plan["id"], f"paused before switching step {step['name']}: approval needed", self._clock())
            return {"route": "stop"}
        plan["status"] = "running"
        save_plan(self._store, plan)
        return {"route": "execute"}

    def _execute(self, state: PlanState) -> dict[str, Any]:
        plan = self._load(state["plan_id"])
        step = self._current(plan)
        assert step is not None
        now = self._clock()
        step["status"] = "running"
        save_plan(self._store, plan)  # persisted before the task starts: an interrupted step shows as running

        ok, error = False, None
        for attempt in range(1, self._settings.max_retries + 2):
            step["attempts"] = attempt
            save_plan(self._store, plan)
            try:
                run_action(self._store, plan, step["name"], step["kind"], attempt, self._fault)
                ok, error = True, None
                break
            except TimeoutError as exc:  # bounded retry, only for timeouts
                error = f"timeout on attempt {attempt}: {exc}"
                log_event(self._store, plan["id"], error, now)
            except Exception as exc:  # not retried: report it and compensate
                error = f"{type(exc).__name__}: {exc}"
                break

        if ok:
            step["status"], step["error"] = "completed", None
            save_plan(self._store, plan)
            log_event(self._store, plan["id"], f"step {step['name']} completed", now)
            notify_crew(self._store, plan, f"{step['name']} completed", now)
            return {"route": "next"}
        step["status"], step["error"] = "failed", error
        plan["last_failure"] = {"action": step["name"], "error": error}
        save_plan(self._store, plan)
        log_event(self._store, plan["id"], f"step {step['name']} failed: {error}", now)
        return {"route": "failed"}

    def _compensate(self, state: PlanState) -> dict[str, Any]:
        plan = self._load(state["plan_id"])
        now = self._clock()
        for step in reversed([s for s in plan["steps"] if s["status"] == "completed"]):
            if not step["compensation"]:
                continue
            comp = step["compensation"]
            try:
                run_action(self._store, plan, comp, ACTIONS[comp], 1, self._fault, compensation=True)
            except Exception as exc:  # a compensation that cannot run halts the plan for a person
                plan["status"] = "halted"
                save_plan(self._store, plan)
                log_event(self._store, plan["id"], f"compensation {comp} could not run: {exc}", now)
                notify_crew(self._store, plan, "halted: compensation needs supervisor", now)
                return {"route": "halt"}
            step["status"] = "compensated"
            save_plan(self._store, plan)
            log_event(self._store, plan["id"], f"compensated {step['name']} with {comp}", now)
            notify_crew(self._store, plan, f"{comp} (compensation)", now)
        return {"route": "ok"}

    def _replan(self, state: PlanState) -> dict[str, Any]:
        plan = self._load(state["plan_id"])
        now = self._clock()
        plan["version"] += 1
        plan["steps"] = [make_step("assess_failure", None)] + self._model.propose(plan["kind"])
        plan["status"] = "awaiting_approval"
        save_plan(self._store, plan)
        log_event(self._store, plan["id"], f"revised plan v{plan['version']} from the last safe state; approval needed", now)
        notify_crew(self._store, plan, f"revised plan v{plan['version']} awaiting approval", now)
        return {"route": "done"}
