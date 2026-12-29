import pytest

from app.llm import ACTIONS, TEMPLATES, OfflineModel, make_step
from app.tools import (
    ApprovalRequired, approve_plan, get_plan, is_approved, mask_sensitive, notices, run_action, save_plan,
)


def test_every_template_action_is_known_and_compensations_are_known():
    for steps in TEMPLATES.values():
        for action, comp in steps:
            assert action in ACTIONS
            assert comp is None or comp in ACTIONS


def test_planner_rejects_an_unknown_action():
    with pytest.raises(ValueError):
        make_step("drain_substation", None)


def test_planner_has_no_template_for_an_unknown_work_order_kind():
    with pytest.raises(ValueError):
        OfflineModel().propose("unknown_kind")


def test_switching_action_refuses_to_run_without_approval(store):
    plan = save_plan(store, {"id": "P1", "version": 1, "steps": [], "work_order_id": "WO-1001"})
    with pytest.raises(ApprovalRequired):
        run_action(store, plan, "isolate_feeder", "switching", 1, None)
    assert store.list("execution") == []


def test_approval_is_recorded_with_the_approvers_identity(store):
    plan = save_plan(store, {"id": "P2", "version": 1, "steps": [], "work_order_id": "WO-1001", "status": "planned"})
    approval = approve_plan(store, "P2", "SUP-01", now=5.0)
    assert approval["approver_id"] == "SUP-01" and is_approved(store, get_plan(store, "P2"))


def test_unknown_supervisor_cannot_approve(store):
    save_plan(store, {"id": "P3", "version": 1, "steps": [], "work_order_id": "WO-1001"})
    with pytest.raises(PermissionError):
        approve_plan(store, "P3", "SUP-99", now=5.0)


def test_a_plan_version_can_be_approved_only_once(store):
    save_plan(store, {"id": "P4", "version": 1, "steps": [], "work_order_id": "WO-1001"})
    approve_plan(store, "P4", "SUP-01", now=5.0)
    with pytest.raises(ValueError):
        approve_plan(store, "P4", "SUP-01", now=6.0)


def test_approval_of_unknown_plan_is_a_key_error(store):
    with pytest.raises(KeyError):
        approve_plan(store, "NOPE", "SUP-01", now=1.0)


def test_a_completed_action_is_not_run_again_for_the_same_version(store):
    plan = save_plan(store, {"id": "P5", "version": 1, "steps": [], "work_order_id": "WO-1001"})
    assert run_action(store, plan, "perform_work", "field", 1, None) is True
    assert run_action(store, plan, "perform_work", "field", 1, None) is False
    assert len(store.list("execution")) == 1


def test_contact_details_are_masked_in_notices(store, planner):
    plan = planner.create_plan("WO-1001")
    planner.run(plan["id"])
    assert all("@example.test" not in n["message"] for n in notices(store, plan["id"]))
    assert mask_sensitive("call crew-north@example.test") == "call [contact masked]"
