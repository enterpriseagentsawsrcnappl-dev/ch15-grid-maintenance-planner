import pytest
from fastapi.testclient import TestClient

from app import main
from app.agent import MaintenancePlanner
from app.config import Settings
from app.llm import OfflineModel
from app.seed import seed
from app.store import MemoryStore

SUP = {"X-Supervisor-Id": "SUP-01"}


@pytest.fixture
def client():
    store = MemoryStore()
    seed(store)
    settings = Settings(max_retries=2)
    main._state.update(store=store, planner=MaintenancePlanner(store, OfflineModel(), settings))
    return TestClient(main.app)


def test_health(client):
    assert client.get("/health/live").json() == {"status": "ok"}


def test_work_orders_are_listed(client):
    assert {w["id"] for w in client.get("/v1/work-orders").json()} == {"WO-1001", "WO-1002"}


def test_create_plan_returns_steps_in_state_planned(client):
    r = client.post("/v1/work-orders/WO-1001/plans")
    body = r.json()
    assert r.status_code == 201 and body["status"] == "planned" and body["version"] == 1
    assert body["steps"][0]["name"] == "notify_crew"


def test_unknown_work_order_is_404_and_plan_lookup_is_inspectable(client):
    assert client.post("/v1/work-orders/WO-9999/plans").status_code == 404
    pid = client.post("/v1/work-orders/WO-1001/plans").json()["id"]
    assert client.get(f"/v1/plans/{pid}").json()["id"] == pid
    assert client.get("/v1/plans/nope").status_code == 404


def test_run_pauses_for_approval_then_approve_then_run_completes(client):
    pid = client.post("/v1/work-orders/WO-1001/plans").json()["id"]
    paused = client.post(f"/v1/plans/{pid}/run").json()
    assert paused["status"] == "awaiting_approval"
    assert client.post(f"/v1/plans/{pid}/approve").status_code == 401
    approval = client.post(f"/v1/plans/{pid}/approve", headers=SUP).json()
    assert approval["approver_id"] == "SUP-01" and approval["version"] == 1
    assert client.post(f"/v1/plans/{pid}/approve", headers=SUP).status_code == 409
    done = client.post(f"/v1/plans/{pid}/run", ).json()
    assert done["status"] == "completed"


def test_resume_is_safe_to_call_on_a_completed_plan(client):
    pid = client.post("/v1/work-orders/WO-1001/plans").json()["id"]
    client.post(f"/v1/plans/{pid}/approve", headers=SUP)
    client.post(f"/v1/plans/{pid}/run")
    assert client.post(f"/v1/plans/{pid}/resume").json()["status"] == "completed"


def test_events_and_notices_are_listed(client):
    pid = client.post("/v1/work-orders/WO-1001/plans").json()["id"]
    client.post(f"/v1/plans/{pid}/run")
    assert client.get(f"/v1/plans/{pid}/events").json()[0]["message"].startswith("plan v1 proposed")
    assert any(n["stage"] == "notify_crew completed" for n in client.get(f"/v1/plans/{pid}/notices").json())


def test_unknown_plan_run_and_approve_are_404(client):
    assert client.post("/v1/plans/nope/run").status_code == 404
    assert client.post("/v1/plans/nope/approve", headers=SUP).status_code == 404


def test_unknown_supervisor_is_unauthenticated(client):
    pid = client.post("/v1/work-orders/WO-1001/plans").json()["id"]
    assert client.post(f"/v1/plans/{pid}/approve", headers={"X-Supervisor-Id": "SUP-99"}).status_code == 401


def test_openapi_documents_every_route(client):
    spec = client.get("/openapi.json").json()
    for path in ("/v1/work-orders", "/v1/work-orders/{work_order_id}/plans", "/v1/plans/{plan_id}",
                 "/v1/plans/{plan_id}/approve", "/v1/plans/{plan_id}/run", "/v1/plans/{plan_id}/resume"):
        assert path in spec["paths"]
        assert "summary" in next(iter(spec["paths"][path].values()))
