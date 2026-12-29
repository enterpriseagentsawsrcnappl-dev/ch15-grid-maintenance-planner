# MCP and Tool Invocations (ch15)

This sequence shows how the workflow invokes its step and notice tools, and how an MCP client reads plan state through the FastMCP server. Step execution checks for a recorded approval before any switching action runs, and a missing approval raises an error that the workflow treats as a failure rather than retrying. The MCP server is read-only: it exposes plan status, plan events and the work-order list.

```mermaid
sequenceDiagram
    participant Graph as LangGraph execute node
    participant Tools as app/tools.py
    participant Store as Store
    participant MCPClient as MCP client (stdio)
    participant MCP as app/mcp_server.py
    Graph->>Tools: run_action(plan, step, kind, attempt)
    alt switching action without approval
        Tools-->>Graph: ApprovalRequired, step failed, compensate
    else approved or non-switching
        Tools->>Store: write execution record (idempotent per version)
        Tools-->>Graph: ok, step completed
    end
    MCPClient->>MCP: plan.status (plan_id)
    MCP->>Store: get_plan
    MCPClient->>MCP: plan.events (plan_id)
    MCP->>Store: plan_events
    MCPClient->>MCP: workorder.list
    MCP->>Store: list_work_orders
```
