"""Demo data: synthetic substation work orders, crews and supervisors. No live grid connection."""

from __future__ import annotations

from app.store import Store

WORK_ORDERS = [
    {"id": "WO-1001", "kind": "feeder_outage", "asset": "FDR-F12", "substation": "SUB-DEMO-NORTH",
     "window": "2026-12-30T06:00:00Z/2026-12-30T10:00:00Z", "crew": "CREW-N1"},
    {"id": "WO-1002", "kind": "transformer_swap", "asset": "TX-T7", "substation": "SUB-DEMO-SOUTH",
     "window": "2026-12-31T22:00:00Z/2027-01-01T02:00:00Z", "crew": "CREW-S2"},
]

CREWS = [
    {"id": "CREW-N1", "name": "Demo Crew North", "contact": "crew-north@example.test"},
    {"id": "CREW-S2", "name": "Demo Crew South", "contact": "crew-south@example.test"},
]

SUPERVISORS = [
    {"id": "SUP-01", "name": "Test Operations Supervisor"},
]


def seed(store: Store) -> None:
    if store.list("work_order"):
        return
    for order in WORK_ORDERS:
        store.put("work_order", order)
    for crew in CREWS:
        store.put("crew", crew)
    for supervisor in SUPERVISORS:
        store.put("supervisor", supervisor)
