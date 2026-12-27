"""Remediation tools: the action catalog and the gated execute step.

execute_action validates the request against the catalog, then hands it to the executor, which
verifies the approval token itself and runs the action at most once (`mcp_servers.execution`).
No access to Docker (decision 18).
"""

from typing import Any

from incident_catalog import ACTIONS, Proposal
from pydantic import BaseModel, ValidationError

from mcp_servers.execution import Execution, Executor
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


def execute_action(
    action: str, params: dict[str, Any], approval_token: str | None, executor: Executor | None
) -> Execution:
    """An unknown action or bad params is invalid input; anything else needs a valid approval
    token, which the executor checks itself. A replay server has no executor and runs nothing."""
    if action not in ACTIONS:
        raise ToolFailureError(ErrorCode.INVALID_INPUT, "action is not in the action catalog")
    try:
        proposal = Proposal(action=action, params=params)
    except ValidationError as exc:
        raise ToolFailureError(ErrorCode.INVALID_INPUT, "params do not match the action") from exc
    if not approval_token:
        raise ToolFailureError(
            ErrorCode.REFUSED, "an approval token is required; nothing was executed"
        )
    if executor is None:
        raise ToolFailureError(
            ErrorCode.REFUSED, "this server replays a recording; nothing was executed"
        )
    return executor.execute(proposal, approval_token)
