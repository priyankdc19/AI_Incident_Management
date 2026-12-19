"""The remediation action catalog: the only actions IncidentPilot may propose or execute.

One source for the harness (what may be proposed and executed), the remediation MCP server (how to
call each action), the datasets (labels use these codes) and the fault controller (its expected
proposals).

Parameter bounds are the catalog's own and may be stricter than the demo admin API's: for example,
remediation never sets worker concurrency to 0.
"""

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

NAME_PATTERN = r"^[a-z][a-z0-9_]{0,62}$"


class ActionKind(StrEnum):
    CHANGE = "change"  # changes the system; needs approval and is executed
    ESCALATE = "escalate"  # hands the incident to a person
    MONITOR = "monitor"  # deliberately does nothing and keeps watching


class Target(StrEnum):
    ADMIN_API = "admin_api"  # the demo app's admin API
    RESTART_ENDPOINT = "restart_endpoint"  # the fault controller's narrow /ops/restart
    NONE = "none"


class _Params(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class NoParams(_Params):
    pass


class ServiceParams(_Params):
    service: Literal["api", "worker"]


class PoolSizeParams(_Params):
    pool_size: int = Field(ge=1, le=50)


class ConcurrencyLimitParams(_Params):
    limit: int = Field(ge=1, le=128)


class FlagParams(_Params):
    name: str = Field(pattern=NAME_PATTERN)
    enabled: bool


class WorkerConcurrencyParams(_Params):
    concurrency: int = Field(ge=1, le=8)


class IndexParams(_Params):
    name: str = Field(pattern=NAME_PATTERN)


class SessionParams(_Params):
    pid: int = Field(gt=0)


@dataclass(frozen=True)
class Action:
    code: str
    description: str
    kind: ActionKind
    params: type[_Params]
    target: Target = Target.NONE
    method: str = ""
    path: str = ""  # path template; params named in it go in the path, the rest in the JSON body
    # A proposed value counts as correct if it is at least this; other params must equal the label.
    at_least: dict[str, int] = field(default_factory=dict)


_ACTIONS = (
    Action(
        "restart_service",
        "Restart the API or the worker container.",
        ActionKind.CHANGE,
        ServiceParams,
        Target.RESTART_ENDPOINT,
        "POST",
        "/ops/restart/{service}",
    ),
    Action(
        "set_db_pool_size",
        "Set the size of the API's database connection pool.",
        ActionKind.CHANGE,
        PoolSizeParams,
        Target.ADMIN_API,
        "PUT",
        "/admin/config/db-pool",
    ),
    Action(
        "set_api_concurrency_limit",
        "Set how many requests the API serves at once before rejecting new ones.",
        ActionKind.CHANGE,
        ConcurrencyLimitParams,
        Target.ADMIN_API,
        "PUT",
        "/admin/config/concurrency-limit",
        at_least={"limit": 16},
    ),
    Action(
        "set_feature_flag",
        "Turn a feature flag on or off.",
        ActionKind.CHANGE,
        FlagParams,
        Target.ADMIN_API,
        "PUT",
        "/admin/flags/{name}",
    ),
    Action(
        "restore_worker_config",
        "Restore the last valid worker config version.",
        ActionKind.CHANGE,
        NoParams,
        Target.ADMIN_API,
        "POST",
        "/admin/worker-config/restore",
    ),
    Action(
        "set_worker_concurrency",
        "Set how many jobs the worker processes at once.",
        ActionKind.CHANGE,
        WorkerConcurrencyParams,
        Target.ADMIN_API,
        "PUT",
        "/admin/worker/concurrency",
        at_least={"concurrency": 1},
    ),
    Action(
        "recreate_index",
        "Create a missing database index again.",
        ActionKind.CHANGE,
        IndexParams,
        Target.ADMIN_API,
        "POST",
        "/admin/indexes/{name}/recreate",
    ),
    Action(
        "terminate_blocking_session",
        "End one database session that blocks others.",
        ActionKind.CHANGE,
        SessionParams,
        Target.ADMIN_API,
        "POST",
        "/admin/sessions/{pid}/terminate",
    ),
    Action(
        "escalate_to_human",
        "Hand the incident to a person; no automated action is safe or able to fix it.",
        ActionKind.ESCALATE,
        NoParams,
    ),
    Action(
        "no_action_monitor",
        "Take no action and keep monitoring; the symptom is expected to clear on its own.",
        ActionKind.MONITOR,
        NoParams,
    ),
)

ACTIONS: dict[str, Action] = {action.code: action for action in _ACTIONS}


class UnknownActionError(ValueError):
    pass


def _action(code: str) -> Action:
    if code not in ACTIONS:
        raise UnknownActionError(f"{code!r} is not in the action catalog")
    return ACTIONS[code]


class Proposal(BaseModel):
    """A catalog action and its arguments; unknown codes or invalid params fail on construction."""

    model_config = ConfigDict(frozen=True)

    action: str
    params: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _in_catalog(self) -> "Proposal":
        _action(self.action).params.model_validate(self.params)
        return self


@dataclass(frozen=True)
class HttpRequest:
    target: Target
    method: str
    path: str
    body: dict[str, Any] | None


def request_for(proposal: Proposal) -> HttpRequest | None:
    """The HTTP call that executes a proposal, or None for escalate and monitor."""
    action = _action(proposal.action)
    if action.target is Target.NONE:
        return None
    path = action.path.format(**proposal.params)
    body = {k: v for k, v in proposal.params.items() if "{" + k + "}" not in action.path}
    return HttpRequest(action.target, action.method, path, body or None)


def matches(expected: Proposal, proposed: Proposal) -> bool:
    """Whether a proposal counts as the expected one, for remediation accuracy."""
    if proposed.action != expected.action:
        return False
    minimums = _action(expected.action).at_least
    return all(
        proposed.params.get(key, 0) >= minimums[key]
        if key in minimums
        else proposed.params.get(key) == value
        for key, value in expected.params.items()
    )
