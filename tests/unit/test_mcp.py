import asyncio

from app import mcp_server
from app.agent import MaintenancePlanner
from app.config import Settings
from app.llm import OfflineModel
from app.seed import seed
from app.store import MemoryStore


def _names():
    return {t.name for t in asyncio.run(mcp_server.mcp.list_tools())}


def test_mcp_server_exposes_read_tools_and_no_approval_tool():
    names = _names()
    assert names == {"plan.status", "plan.events", "workorder.list"}
    assert not any("approve" in n for n in names)


def test_mcp_plan_status_uses_the_bound_store():
    store = MemoryStore()
    seed(store)
    mcp_server.bind_store(store)
    plan = MaintenancePlanner(store, OfflineModel(), Settings()).create_plan("WO-1001")
    out = str(asyncio.run(mcp_server.mcp.call_tool("plan.status", {"plan_id": plan["id"]})))
    assert "WO-1001" in out and "planned" in out
