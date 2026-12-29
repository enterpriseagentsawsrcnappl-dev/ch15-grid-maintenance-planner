# Request Flow: Create, Run and Approve a Plan (ch15)

This sequence follows the REST path from creating a plan from a work order, through a run that the LangGraph workflow pauses at a switching step, to the approval and the resumed run. Each step write is persisted before the step starts, and the crew is notified after each stage. The response returns the plan state with its steps.

```mermaid
sequenceDiagram
    participant Client as Operator client
    participant API as app/main.py
    participant Planner as MaintenancePlanner
    participant Graph as LangGraph workflow
    participant Tools as app/tools.py
    participant Store as Store
    Client->>API: POST /v1/work-orders/work_order_id/plans
    API->>Planner: create_plan(work_order_id)
    Planner->>Store: save plan v1 (planned)
    API-->>Client: 201 PlanOut
    Client->>API: POST /v1/plans/plan_id/run
    API->>Planner: run(plan_id)
    Planner->>Graph: invoke next_step
    Graph->>Tools: is_approved? (switching step)
    Graph-->>Planner: stop, status awaiting_approval
    Client->>API: POST /v1/plans/plan_id/approve (supervisor header)
    API->>Tools: approve_plan (version recorded)
    Client->>API: POST /v1/plans/plan_id/resume
    API->>Planner: run(plan_id)
    Planner->>Graph: execute steps, notify crew after each
    Graph->>Tools: run_action, notify_crew
    Tools->>Store: execution, notice and event records
    Graph-->>Planner: completed
    API-->>Client: 200 PlanOut (status and steps)
```
