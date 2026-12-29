"""MCP server exposing the planner's read tools (Model Context Protocol, official Python SDK / FastMCP).

Run over stdio for an MCP client:  python -m app.mcp_server
Planning and running stay on the REST API. Approval is never an MCP tool: a named supervisor approves on the API.
"""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP

from app import tools as grid_tools
from app.config import get_settings
from app.store import Store, build_store

mcp = FastMCP("grid-maintenance")
_store: Store | None = None


def bind_store(store: Store) -> None:
    global _store
    _store = store


def _s() -> Store:
    global _store
    if _store is None:
        bind_store(build_store(get_settings().database_url))
    assert _store is not None
    return _store


@mcp.tool(name="plan.status")
def plan_status(plan_id: str) -> dict[str, Any] | None:
    """Plan version, status, steps and the last failure, for inspection at any time."""
    return grid_tools.get_plan(_s(), plan_id)


@mcp.tool(name="plan.events")
def plan_events(plan_id: str) -> list[dict[str, Any]]:
    """Audit events for the plan, in order."""
    return grid_tools.plan_events(_s(), plan_id)


@mcp.tool(name="workorder.list")
def workorder_list() -> list[dict[str, Any]]:
    """Synthetic work orders the planner can plan for."""
    return grid_tools.list_work_orders(_s())


if __name__ == "__main__":
    mcp.run()
