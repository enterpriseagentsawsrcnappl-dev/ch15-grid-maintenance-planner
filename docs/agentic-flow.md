# Agentic Flow: Plan Workflow States (ch15)

This state diagram is the LangGraph workflow in `MaintenancePlanner`, with its `next_step`, `execute`, `compensate` and `replan` nodes and the plan statuses they write. A failed step is compensated in reverse order, and the workflow then either halts for a person or replans a new version that waits for approval. The graph stops at every switching step until a supervisor approval exists for that plan version.

```mermaid
stateDiagram-v2
    [*] --> Planned
    Planned --> NextStep: run
    NextStep --> AwaitingApproval: switching step, no approval
    NextStep --> Execute: step pending or running
    NextStep --> Completed: no step left
    Execute --> NextStep: step completed (crew notified)
    Execute --> Compensate: step failed after bounded retries
    Compensate --> Halted: compensation cannot run
    Compensate --> Replan: completed steps compensated
    Replan --> AwaitingApproval: version plus 1, assess_failure first
    AwaitingApproval --> NextStep: approve then resume
    Completed --> [*]
    Halted --> [*]
```
