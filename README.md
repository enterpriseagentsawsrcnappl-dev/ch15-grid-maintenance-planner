# Grid Maintenance Planner with Recovery (ch15)

Plans a planned outage on a substation from a work order, runs it as a workflow, and recovers when a step fails.
A failed step runs its compensating action (for example, restoring a feeder), then the planner produces a revised
plan that a supervisor must approve. Switching steps never run without a recorded approval. All data is synthetic,
and nothing here sends a command to a real grid.

This is a teaching exercise for chapter 15. The code runs locally with no AWS credentials. It is not production code.

## Architecture and flow diagrams

Short forms. Full diagrams with notes are in [docs/architecture.md](docs/architecture.md), [docs/request-flow.md](docs/request-flow.md), [docs/agentic-flow.md](docs/agentic-flow.md) and [docs/mcp-agent-invocations.md](docs/mcp-agent-invocations.md).

Components:

```mermaid
flowchart LR
    Supervisor["Supervisor (REST)"] --> API["app/main.py FastAPI"]
    API --> Planner["app/agent.py MaintenancePlanner (LangGraph)"]
    Planner --> Tools["app/tools.py steps, approval, notices"]
    Tools --> Store["app/store.py Store"]
```

Request flow:

```mermaid
sequenceDiagram
    participant Client as Operator client
    participant API as app/main.py
    participant Planner as MaintenancePlanner
    Client->>API: POST /v1/plans/plan_id/run
    API->>Planner: run(plan_id)
    Planner-->>API: plan state (awaiting_approval or completed)
    API-->>Client: 200 PlanOut
```

Agentic flow:

```mermaid
stateDiagram-v2
    [*] --> Planned
    Planned --> NextStep: run
    NextStep --> AwaitingApproval: switching step, no approval
    NextStep --> Execute: step pending
    Execute --> NextStep: completed
    Execute --> Compensate: failed
    Compensate --> Replan: compensated
    Replan --> AwaitingApproval
    NextStep --> Completed: no step left
    Completed --> [*]
```

MCP and tool invocations:

```mermaid
sequenceDiagram
    participant Graph as LangGraph execute node
    participant MCP as app/mcp_server.py (FastMCP)
    participant Tools as app/tools.py
    Graph->>Tools: run_action (approval checked for switching steps)
    MCP->>Tools: plan.status, plan.events, workorder.list
```

## Architecture

```
work order ──► planner (template, checked against ACTIONS) ──► plan v1 (status: planned)
                                       │
POST /run ──► LangGraph workflow (app/agent.py)
   next_step ──► switching step and no approval? ──► stop: awaiting_approval
        │ ok
        ▼
   execute (one step; timeouts retried up to GRID_MAX_RETRIES, other errors not retried)
        │ ok ──► notify crew (SNS stand-in) ──► next_step ...
        │ failed
        ▼
   compensate (completed steps, reverse order: restore_feeder, remove_lockout_tags, ...)
        │ a compensation cannot run ──► halted (a person decides)
        ▼
   replan: version + 1 = assess_failure + the template steps (status: awaiting_approval)
```

| Concern | Where it lives |
|---------|----------------|
| Step tasks (Lambda stand-in) | `run_action` in `app/tools.py`, idempotent per plan version |
| Human approval (Systems Manager stand-in) | `approve_plan` and `is_approved` in `app/tools.py`; one approval per plan version |
| Crew notices (SNS stand-in) | `notify_crew`, one notice per stage |
| Plan state and audit | `plan`, `plan_event` records, written after every transition |
| Planner | `app/llm.py`: `OfflineModel` templates; Bedrock adapter (not exercised) |

| File | Role |
|------|------|
| `app/agent.py` | `MaintenancePlanner`: the LangGraph workflow with nodes next_step, execute, compensate, replan |
| `app/tools.py` | Step tasks, approvals, notices, audit events, masking |
| `app/llm.py` | Action catalogue (`ACTIONS`), the two plan templates, planner adapters |
| `app/mcp_server.py` | FastMCP server: read-only plan and work-order tools |
| `app/main.py` | REST API with Swagger at `/docs` and OpenAPI at `/openapi.json` |
| `app/store.py`, `app/seed.py`, `app/config.py` | Store protocol, synthetic work orders/crews/supervisors, settings (`GRID_` prefix) |

Key rules:

- A switching step (`isolate_feeder`, `restore_feeder`, and the transformer equivalents) and its compensation run only under an approval recorded for the plan's current version. The workflow pauses in `awaiting_approval` before the first switching step.
- The approver is the supervisor named in the `X-Supervisor-Id` header, checked against the supervisor list. Approving is not an MCP tool.
- A failure is never reported as success. A timeout is retried a bounded number of times; the step then fails and compensation runs.
- A step left in `running` (the worker was lost) is run again on resume. A step that already succeeded for that version is not run again.
- Crew contact details are masked in notices and audit events.
- LangGraph is used because the workflow has an approval gate and saga compensation.

## Endpoints

| Method | Path | Auth | Purpose |
|--------|------|------|---------|
| GET | `/health/live`, `/health/ready` | none | Probes |
| GET | `/v1/work-orders` | none | Synthetic work orders |
| POST | `/v1/work-orders/{id}/plans` | none | Planner proposes plan v1 (201) |
| GET | `/v1/plans/{id}` | none | Plan state, version, every step and the last failure |
| GET | `/v1/plans/{id}/events` | none | Audit events in order |
| GET | `/v1/plans/{id}/notices` | none | Crew notices sent at each stage |
| POST | `/v1/plans/{id}/approve` | `X-Supervisor-Id` | Approve the current version (409 if already approved) |
| POST | `/v1/plans/{id}/run` | none | Run until completion, a pause for approval, or a replan |
| POST | `/v1/plans/{id}/resume` | none | Resume after an interruption (same workflow; completed steps are skipped) |

Errors use `{"code", "message"}`. Interactive docs: http://localhost:19015/docs.

## MCP tools

Run over stdio with `python -m app.mcp_server`.

| Tool | Arguments | Returns |
|------|-----------|---------|
| `plan.status` | `plan_id` | Plan version, status, steps, last failure |
| `plan.events` | `plan_id` | Audit events |
| `workorder.list` | none | Work orders |

## Run with Docker Compose

```
docker compose up --build
curl -X POST http://localhost:19015/v1/work-orders/WO-1001/plans
curl -X POST http://localhost:19015/v1/plans/<plan-id>/run               # pauses before isolate_feeder
curl -X POST -H "X-Supervisor-Id: SUP-01" http://localhost:19015/v1/plans/<plan-id>/approve
curl -X POST http://localhost:19015/v1/plans/<plan-id>/run               # completes
docker compose down
```

Ports: API `19015`, PostgreSQL `25015`. Synthetic supervisor: `SUP-01`.

### Verified results (Docker Compose, this machine)

- `GET /health/live` returned `{"status":"ok"}`.
- Creating a plan for WO-1001 and running it returned `awaiting_approval`, with step 1 `completed` and step 2 (`isolate_feeder`, switching) `pending`.
- Approval without the `X-Supervisor-Id` header returned HTTP 401 `unauthenticated`.
- `POST /approve` as `SUP-01` returned HTTP 200 with the approval record (version 1).
- Running again returned `completed`, with all 7 steps `completed`, and 8 crew notices were recorded.

## Tests

```
python -m pytest -q tests/unit --cov=app --cov-report=term
```

Measured: **63 passed**, line coverage **91%** of `app/`. The uncovered lines are the Bedrock adapter and the
PostgresStore (exercised by the Compose check above).

Acceptance criteria as tests:

- `test_every_injected_step_failure_leads_to_compensation_and_a_revised_plan`: parametrised over every step of both
  templates, failing with an error and with a timeout. That is 28 cases, above the 20 required by the acceptance criteria. Each case checks
  the compensations, the revised plan (version 2, `assess_failure` first, awaiting approval) and the crew notice.
- `test_no_switching_step_runs_without_a_recorded_approval`, and `test_switching_action_refuses_to_run_without_approval` in `test_tools.py`
- `test_plan_state_can_be_inspected_at_any_time`
- `test_workflow_resumes_after_a_lambda_timeout_without_compensating`
- `test_workflow_resumes_after_worker_loss_and_does_not_repeat_completed_steps`: a `BaseException` stands in for a lost worker; a new planner resumes the plan.
- `test_timeout_is_retried_a_bounded_number_of_times_then_compensated`
- `test_every_stage_sends_a_crew_notice`

Other tests cover approval identity and re-approval, compensation halting the plan when it cannot run, and the API and MCP surface.

## Not exercised

- **AWS Step Functions**: the saga is a LangGraph workflow in process. No state machine is deployed.
- **AWS Lambda** step tasks and **Lambda timeouts**: a timeout is a `TimeoutError` injected by the test. No real Lambda timeout occurred.
- **Amazon Bedrock** planner (`BedrockModel`, `GRID_MODEL_PROVIDER=bedrock`): not called by any test.
- **Amazon SNS** notices: records in the Store, not published.
- **AWS Systems Manager** approval record: an approval record in the Store. Identity is a header check, not AWS IAM.
- **Amazon DynamoDB** plan state and **Amazon EventBridge**: the Store is PostgreSQL or memory.
- **Step timeouts with real clocks**: `GRID_STEP_TIMEOUT_SECONDS` is configured but not enforced on in-process calls.
- Live switching, real SCADA integration and safety interlocks are out of scope.
- Production readiness is not claimed from local tests.
