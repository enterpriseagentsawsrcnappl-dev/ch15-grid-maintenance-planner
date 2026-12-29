"""HTTP API for the grid maintenance planner. Swagger UI at /docs, OpenAPI at /openapi.json.

Approval is recorded against the supervisor id in the X-Supervisor-Id header (set by the operations identity).
This is a synthetic planner: nothing here sends a switching command to a grid.
"""

from __future__ import annotations

from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app import mcp_server
from app import tools as grid_tools
from app.agent import MaintenancePlanner
from app.config import Settings, get_settings
from app.llm import build_model
from app.seed import seed
from app.store import Store, build_store

app = FastAPI(
    title="Grid Maintenance Planner with Recovery (ch15)",
    version="0.1.0",
    description="Plans a substation outage as a LangGraph workflow. Each step runs as a task; a failed step runs "
                "compensation and a revised plan. Switching steps need a recorded supervisor approval. "
                "PRD: PRD-CH15-GRID-MAINTENANCE-PLANNER.",
)


class StepOut(BaseModel):
    name: str
    kind: str
    compensation: str | None
    status: str
    attempts: int
    error: str | None


class PlanOut(BaseModel):
    id: str
    work_order_id: str
    kind: str
    version: int
    status: str = Field(description="planned, running, awaiting_approval, completed, halted")
    steps: list[StepOut]
    last_failure: dict[str, Any] | None


class WorkOrderOut(BaseModel):
    id: str
    kind: str
    asset: str
    substation: str
    window: str
    crew: str


class ApprovalOut(BaseModel):
    plan_id: str
    version: int
    approver_id: str
    approved_at: float


class EventOut(BaseModel):
    plan_id: str
    message: str
    at: float


class NoticeOut(BaseModel):
    plan_id: str
    crew: str
    stage: str
    message: str
    at: float


class ErrorOut(BaseModel):
    code: str
    message: str


_state: dict[str, Any] = {}


def get_store() -> Store:
    return _state["store"]


def get_planner() -> MaintenancePlanner:
    return _state["planner"]


def get_supervisor_id(request: Request) -> str:
    supervisor_id = request.headers.get("X-Supervisor-Id")
    if not supervisor_id:
        raise HTTPException(status_code=401, detail={"code": "unauthenticated", "message": "X-Supervisor-Id header is required"})
    if get_store().get("supervisor", supervisor_id) is None:
        raise HTTPException(status_code=401, detail={"code": "unauthenticated", "message": "unknown supervisor"})
    return supervisor_id


@app.on_event("startup")
def startup() -> None:
    settings: Settings = get_settings()
    store = build_store(settings.database_url)
    seed(store)
    _state["store"] = store
    _state["planner"] = MaintenancePlanner(store, build_model(settings), settings)
    mcp_server.bind_store(store)


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
    detail = exc.detail if isinstance(exc.detail, dict) else {"code": "error", "message": str(exc.detail)}
    return JSONResponse(status_code=exc.status_code, content=detail)


def _plan_out(plan: dict[str, Any]) -> PlanOut:
    return PlanOut(id=plan["id"], work_order_id=plan["work_order_id"], kind=plan["kind"], version=plan["version"],
                   status=plan["status"], steps=[StepOut(**{k: s[k] for k in StepOut.model_fields}) for s in plan["steps"]],
                   last_failure=plan["last_failure"])


@app.get("/health/live", tags=["health"], summary="Liveness probe")
def live() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/health/ready", tags=["health"], summary="Readiness probe")
def ready() -> dict[str, Any]:
    settings = get_settings()
    return {"status": "ok", "model": settings.model_provider, "store": "postgres" if settings.database_url else "memory"}


@app.get("/v1/work-orders", response_model=list[WorkOrderOut], tags=["work orders"], summary="List synthetic work orders")
def work_orders(store: Store = Depends(get_store)) -> list[WorkOrderOut]:
    return [WorkOrderOut(**w) for w in grid_tools.list_work_orders(store)]


@app.post("/v1/work-orders/{work_order_id}/plans", response_model=PlanOut, status_code=201, tags=["plans"],
          summary="Ask the planner for a step-by-step plan for a work order",
          responses={404: {"model": ErrorOut}, 422: {"model": ErrorOut}})
def create_plan(work_order_id: str) -> PlanOut:
    try:
        return _plan_out(get_planner().create_plan(work_order_id))
    except KeyError:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "work order not found"})
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"code": "no_template", "message": str(exc)})


@app.get("/v1/plans/{plan_id}", response_model=PlanOut, tags=["plans"], summary="Plan state: version, status and steps",
         responses={404: {"model": ErrorOut}})
def plan(plan_id: str, store: Store = Depends(get_store)) -> PlanOut:
    found = grid_tools.get_plan(store, plan_id)
    if found is None:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "plan not found"})
    return _plan_out(found)


@app.get("/v1/plans/{plan_id}/events", response_model=list[EventOut], tags=["plans"], summary="Audit events for the plan")
def events(plan_id: str, store: Store = Depends(get_store)) -> list[EventOut]:
    return [EventOut(plan_id=e["plan_id"], message=e["message"], at=e["at"]) for e in grid_tools.plan_events(store, plan_id)]


@app.get("/v1/plans/{plan_id}/notices", response_model=list[NoticeOut], tags=["plans"], summary="Crew notices sent at each stage")
def notices(plan_id: str, store: Store = Depends(get_store)) -> list[NoticeOut]:
    return [NoticeOut(**n) for n in grid_tools.notices(store, plan_id)]


@app.post("/v1/plans/{plan_id}/approve", response_model=ApprovalOut, tags=["plans"],
          summary="Supervisor approves the current plan version (needed before switching)",
          responses={401: {"model": ErrorOut}, 404: {"model": ErrorOut}, 409: {"model": ErrorOut}})
def approve(plan_id: str, supervisor_id: str = Depends(get_supervisor_id)) -> ApprovalOut:
    import time

    try:
        return ApprovalOut(**grid_tools.approve_plan(get_store(), plan_id, supervisor_id, time.time()))
    except KeyError:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "plan not found"})
    except ValueError as exc:
        raise HTTPException(status_code=409, detail={"code": "already_approved", "message": str(exc)})


@app.post("/v1/plans/{plan_id}/run", response_model=PlanOut, tags=["plans"],
          summary="Run the plan until it completes, pauses for approval, or is replanned",
          responses={404: {"model": ErrorOut}})
def run(plan_id: str) -> PlanOut:
    try:
        return _plan_out(get_planner().run(plan_id))
    except KeyError:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "plan not found"})


@app.post("/v1/plans/{plan_id}/resume", response_model=PlanOut, tags=["plans"],
          summary="Resume a plan after an interruption (completed steps are not run again)",
          responses={404: {"model": ErrorOut}})
def resume(plan_id: str) -> PlanOut:
    try:
        return _plan_out(get_planner().run(plan_id))
    except KeyError:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "plan not found"})
