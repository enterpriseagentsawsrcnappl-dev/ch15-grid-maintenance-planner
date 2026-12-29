"""Planner adapter. The planner proposes steps from a template; the agent checks every step against policy.

OfflineModel is deterministic and is used for tests and the local demo.
BedrockModel asks a Bedrock model for a plan in JSON when GRID_MODEL_PROVIDER=bedrock. It needs AWS
credentials and is not used in tests. Either way the steps are validated against ACTIONS before use.
"""

from __future__ import annotations

import json
from typing import Any, Protocol

from app.config import Settings

# Every action the workflow may run, with its kind. "switching" actions need a supervisor approval.
ACTIONS: dict[str, str] = {
    "notify_crew": "notify", "notify_crew_cancelled": "notify",
    "isolate_feeder": "switching", "restore_feeder": "switching",
    "isolate_transformer": "switching", "restore_transformer": "switching",
    "verify_isolation": "check", "verify_restoration": "check", "assess_failure": "check",
    "apply_lockout_tags": "field", "remove_lockout_tags": "field",
    "perform_work": "field", "swap_transformer": "field",
}

# Forward steps per work-order kind: (action, compensating action or None).
TEMPLATES: dict[str, list[tuple[str, str | None]]] = {
    "feeder_outage": [
        ("notify_crew", "notify_crew_cancelled"),
        ("isolate_feeder", "restore_feeder"),
        ("verify_isolation", None),
        ("apply_lockout_tags", "remove_lockout_tags"),
        ("perform_work", None),
        ("restore_feeder", None),
        ("verify_restoration", None),
    ],
    "transformer_swap": [
        ("notify_crew", "notify_crew_cancelled"),
        ("isolate_transformer", "restore_transformer"),
        ("verify_isolation", None),
        ("apply_lockout_tags", "remove_lockout_tags"),
        ("swap_transformer", None),
        ("restore_transformer", None),
        ("verify_restoration", None),
    ],
}


def make_step(action: str, compensation: str | None) -> dict[str, Any]:
    if action not in ACTIONS or (compensation is not None and compensation not in ACTIONS):
        raise ValueError(f"unknown action in plan: {action} / {compensation}")
    return {"name": action, "kind": ACTIONS[action], "compensation": compensation,
            "status": "pending", "attempts": 0, "error": None}


class PlannerModel(Protocol):
    name: str

    def propose(self, work_order_kind: str) -> list[dict[str, Any]]: ...


class OfflineModel:
    name = "offline-template-v1"

    def propose(self, work_order_kind: str) -> list[dict[str, Any]]:
        if work_order_kind not in TEMPLATES:
            raise ValueError(f"no plan template for {work_order_kind}")
        return [make_step(action, comp) for action, comp in TEMPLATES[work_order_kind]]


class BedrockModel:
    """Asks a Bedrock model for steps as a JSON list. Needs AWS credentials; not used in tests."""

    name = "bedrock"

    def __init__(self, settings: Settings) -> None:
        import boto3

        self._client = boto3.client("bedrock-runtime", region_name=settings.aws_region)
        self._model_id = settings.bedrock_model_id

    def propose(self, work_order_kind: str) -> list[dict[str, Any]]:
        resp = self._client.converse(
            modelId=self._model_id,
            messages=[{"role": "user", "content": [{"text":
                "Return a JSON list of objects with keys action and compensation for a planned outage of kind "
                f"{work_order_kind}. Actions must come from: {', '.join(ACTIONS)}. JSON only."}]}],
            inferenceConfig={"maxTokens": 600, "temperature": 0},
        )
        steps = json.loads(resp["output"]["message"]["content"][0]["text"])
        return [make_step(s["action"], s.get("compensation")) for s in steps]


def build_model(settings: Settings) -> PlannerModel:
    if settings.model_provider == "bedrock":
        return BedrockModel(settings)
    return OfflineModel()
