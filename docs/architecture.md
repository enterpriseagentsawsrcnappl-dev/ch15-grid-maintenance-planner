# Architecture: Grid Maintenance Planner (ch15)

This diagram shows the REST and MCP entry points, the LangGraph workflow in `MaintenancePlanner`, the planner model, and the step, approval and notice helpers around it. Step tasks stand in for Lambda, notices stand in for SNS, and the approval record stands in for Systems Manager, all as local code over the store. Switching steps cannot run without a recorded supervisor approval.

```mermaid
flowchart LR
    Supervisor["Supervisor (REST, approval header)"] --> API["app/main.py FastAPI routes"]
    API --> Planner["app/agent.py MaintenancePlanner (LangGraph)"]
    Planner --> Model["app/llm.py PlannerModel (template or Bedrock)"]
    Planner --> Actions["app/tools.py run_action (Lambda stand-in)"]
    Planner --> Notices["app/tools.py notify_crew (SNS stand-in)"]
    Planner --> Approval["app/tools.py is_approved (approval record)"]
    Actions --> Store["app/store.py Store (PostgreSQL or in-memory)"]
    Notices --> Store
    Approval --> Store
    API --> Store
    MCP["app/mcp_server.py FastMCP tools"] --> Store
```
