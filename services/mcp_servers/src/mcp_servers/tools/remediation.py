"""Remediation tools: the action catalog and the gated execute step.

Until approval verification exists (Phase 6), execute_action validates the request against the
catalog and refuses it: without a token, and also with one. It has no client for the admin API or
the restart endpoint yet, and never any access to Docker (decision 18).
"""

from typing import Any

from incident_catalog import ACTIONS, Proposal
from pydantic import BaseModel, ValidationError

from mcp_servers.models import ErrorCode, ToolFailureError


class ActionInfo(BaseModel):
    code: str
    description: str
    kind: str
    params_schema: dict[str, Any]
    minimums: dict[str, int]


class ActionList(BaseModel):
    actions: list[ActionInfo]


def list_actions() -> ActionList:
    return ActionList(
        actions=[
            ActionInfo(
                code=a.code,
                description=a.description,
                kind=a.kind.value,
                params_schema=a.params.model_json_schema(),
                minimums=a.at_least,
            )
            for a in ACTIONS.values()
        ]
    )


def execute_action(action: str, params: dict[str, Any], approval_token: str | None) -> None:
    """Refuse: an unknown action or bad params is invalid input; anything else needs approval."""
    if action not in ACTIONS:
        raise ToolFailureError(ErrorCode.INVALID_INPUT, "action is not in the action catalog")
    try:
        Proposal(action=action, params=params)
    except ValidationError as exc:
        raise ToolFailureError(ErrorCode.INVALID_INPUT, "params do not match the action") from exc
    if not approval_token:
        raise ToolFailureError(
            ErrorCode.REFUSED, "an approval token is required; nothing was executed"
        )
    raise ToolFailureError(
        ErrorCode.REFUSED,
        "approval tokens cannot be verified yet; nothing was executed",
    )
