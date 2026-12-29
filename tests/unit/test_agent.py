import pytest

from app.llm import TEMPLATES
from app.tools import approve_plan, executions, get_plan, notices, plan_events
from tests.unit.conftest import make_planner

ALL_CASES = [(kind, index, mode)
             for kind, steps in TEMPLATES.items()
             for index in range(len(steps))
             for mode in ("error", "timeout")]


class Injector:
    """Fails one named action on every attempt (mode error or timeout)."""

    def __init__(self, action: str, mode: str) -> None:
        self.action, self.mode, self.calls = action, mode, 0

    def __call__(self, plan_id, action, attempt):
        if action == self.action:
            self.calls += 1
            if self.mode == "timeout":
                raise TimeoutError("injected timeout")
            raise RuntimeError("injected step failure")


def _approved_plan(planner, store, work_order="WO-1001"):
    plan = planner.create_plan(work_order)
    approve_plan(store, plan["id"], "SUP-01", now=1.0)
    return plan


def test_plan_pauses_before_the_first_switching_step_until_approved(planner, store):
    plan = planner.create_plan("WO-1001")
    paused = planner.run(plan["id"])
    assert paused["status"] == "awaiting_approval"
    assert [s["status"] for s in paused["steps"]][:1] == ["completed"]
    assert paused["steps"][1]["name"] == "isolate_feeder" and paused["steps"][1]["status"] == "pending"


def test_no_switching_step_runs_without_a_recorded_approval(planner, store):
    plan = planner.create_plan("WO-1002")
    planner.run(plan["id"])
    assert all(e["action_kind"] != "switching" for e in executions(store, plan["id"]))


def test_approved_plan_runs_to_completion_with_every_step_done_once(planner, store):
    plan = _approved_plan(planner, store)
    done = planner.run(plan["id"])
    assert done["status"] == "completed" and all(s["status"] == "completed" for s in done["steps"])
    actions = [e["action"] for e in executions(store, plan["id"])]
    assert len(actions) == len(set(actions)) == len(TEMPLATES["feeder_outage"])


@pytest.mark.parametrize("kind,index,mode", ALL_CASES)
def test_every_injected_step_failure_leads_to_compensation_and_a_revised_plan(store, settings, kind, index, mode):
    """Acceptance: each injected step failure runs compensation and produces a revised plan (28 cases)."""
    work_order = {"feeder_outage": "WO-1001", "transformer_swap": "WO-1002"}[kind]
    action = TEMPLATES[kind][index][0]
    planner = make_planner(store, settings, fault=Injector(action, mode))
    plan = _approved_plan(planner, store, work_order)
    result = planner.run(plan["id"])

    assert result["version"] == 2 and result["status"] == "awaiting_approval"
    assert result["steps"][0]["name"] == "assess_failure"
    assert result["last_failure"]["action"] == action
    completed_before = plan["steps"][:index]
    comp_events = [e for e in plan_events(store, plan["id"]) if e["message"].startswith("compensated")]
    expected = [s["compensation"] for s in completed_before if s["compensation"]]
    assert len(comp_events) == len(expected)
    assert any(n["stage"].startswith("revised plan") for n in notices(store, plan["id"]))


def test_timeout_is_retried_a_bounded_number_of_times_then_compensated(store, settings):
    injector = Injector("perform_work", "timeout")
    planner = make_planner(store, settings, fault=injector)
    plan = _approved_plan(planner, store)
    result = planner.run(plan["id"])
    assert injector.calls == settings.max_retries + 1
    assert result["version"] == 2


def test_workflow_resumes_after_a_lambda_timeout_without_compensating(store, settings):
    class TimeoutOnce:
        calls = 0

        def __call__(self, plan_id, action, attempt):
            if action == "perform_work" and attempt == 1:
                raise TimeoutError("lambda timed out")

    planner = make_planner(store, settings, fault=TimeoutOnce())
    plan = _approved_plan(planner, store)
    done = planner.run(plan["id"])
    assert done["status"] == "completed" and done["version"] == 1
    assert not any(e["message"].startswith("compensated") for e in plan_events(store, plan["id"]))


class WorkerLost(BaseException):
    """Simulates the worker process dying in the middle of a step (not an ordinary exception)."""


def test_workflow_resumes_after_worker_loss_and_does_not_repeat_completed_steps(store, settings):
    class LoseWorkerOnce:
        lost = False

        def __call__(self, plan_id, action, attempt):
            if action == "apply_lockout_tags" and not self.lost:
                self.lost = True
                raise WorkerLost()

    planner = make_planner(store, settings, fault=LoseWorkerOnce())
    plan = _approved_plan(planner, store)
    with pytest.raises(BaseException):
        planner.run(plan["id"])
    state = get_plan(store, plan["id"])
    assert [s["status"] for s in state["steps"] if s["name"] == "apply_lockout_tags"] == ["running"]

    resumed = make_planner(store, settings).run(plan["id"])  # a new worker picks the plan up
    assert resumed["status"] == "completed"
    counts = {}
    for e in executions(store, plan["id"]):
        counts[e["action"]] = counts.get(e["action"], 0) + 1
    assert counts["notify_crew"] == 1 and counts["isolate_feeder"] == 1 and counts["apply_lockout_tags"] == 1


def test_plan_state_can_be_inspected_at_any_time(planner, store):
    plan = planner.create_plan("WO-1001")
    assert planner.run(plan["id"])["status"] == "awaiting_approval"
    assert plan_events(store, plan["id"])[0]["message"].startswith("plan v1 proposed")
    assert "paused before switching step isolate_feeder" in plan_events(store, plan["id"])[-1]["message"]


def test_every_stage_sends_a_crew_notice(store, settings):
    planner = make_planner(store, settings)
    plan = _approved_plan(planner, store)
    planner.run(plan["id"])
    stages = [n["stage"] for n in notices(store, plan["id"])]
    assert "notify_crew completed" in stages and "plan completed" in stages
    assert len(stages) >= len(TEMPLATES["feeder_outage"])


def test_compensation_that_cannot_run_halts_the_plan_for_a_person(store, settings):
    class BrokenCompensation:
        def __call__(self, plan_id, action, attempt):
            if action == "perform_work" or action == "compensate:restore_feeder":
                raise RuntimeError("injected")

    planner = make_planner(store, settings, fault=BrokenCompensation())
    plan = _approved_plan(planner, store)
    result = planner.run(plan["id"])
    assert result["status"] == "halted" and result["version"] == 1
    assert any("halted" in n["stage"] for n in notices(store, plan["id"]))


def test_compensations_run_under_the_approval_for_the_version(store, settings):
    planner = make_planner(store, settings, fault=Injector("perform_work", "error"))
    plan = _approved_plan(planner, store)
    planner.run(plan["id"])
    comp = [e for e in executions(store, plan["id"]) if e["key"] == "comp:restore_feeder"]
    assert len(comp) == 1 and comp[0]["action_kind"] == "switching" and comp[0]["version"] == 1


def test_unknown_plan_run_is_a_key_error(planner):
    with pytest.raises(KeyError):
        planner.run("does-not-exist")


def test_unknown_work_order_is_a_key_error(planner):
    with pytest.raises(KeyError):
        planner.create_plan("WO-9999")


def test_planner_graph_has_the_workflow_nodes(planner):
    nodes = set(planner._graph.get_graph().nodes)
    assert {"next_step", "execute", "compensate", "replan"} <= nodes
