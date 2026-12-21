"""What the dataset knows about each fault: group, root-cause code and the alerts it opens with.

The alert sets are the ones the inject-fix-recover check proved (docs/FAULTS.md); groups and codes
come from docs/SPEC.md 5.4 and docs/DATASETS.md 4.1.
"""

from dataclasses import dataclass
from enum import StrEnum

from fault_controller.faults import FaultType


class Group(StrEnum):
    EASY = "easy"
    ERRORS = "errors"
    LATENCY = "latency"
    NO_ACTION = "no_action"


@dataclass(frozen=True)
class FaultInfo:
    group: Group
    root_cause_code: str
    alerts: frozenset[str]


ERRORS = frozenset({"ApiHighErrorRate"})
ERRORS_OR_LATENCY = frozenset({"ApiHighErrorRate", "ApiHighLatency"})

FAULTS: dict[FaultType, FaultInfo] = {
    FaultType.API_DOWN: FaultInfo(Group.EASY, "service_down", frozenset({"ApiUnavailable"})),
    FaultType.API_CONCURRENCY_LIMIT_TOO_LOW: FaultInfo(
        Group.ERRORS, "concurrency_limit_too_low", ERRORS
    ),
    FaultType.DB_CONNECTION_LEAK: FaultInfo(Group.LATENCY, "connection_leak", ERRORS_OR_LATENCY),
    FaultType.MISSING_INDEX: FaultInfo(Group.LATENCY, "missing_index", ERRORS_OR_LATENCY),
    FaultType.LOCK_CONTENTION: FaultInfo(Group.LATENCY, "blocking_session", ERRORS_OR_LATENCY),
    FaultType.FX_PROVIDER_SLOW: FaultInfo(Group.LATENCY, "dependency_slow", ERRORS_OR_LATENCY),
    FaultType.FX_PROVIDER_ERRORS: FaultInfo(Group.ERRORS, "dependency_errors", ERRORS),
    FaultType.BAD_FEATURE_FLAG: FaultInfo(Group.ERRORS, "faulty_feature_flag", ERRORS),
    FaultType.WORKER_BAD_CONFIG: FaultInfo(
        Group.EASY, "worker_config_invalid", frozenset({"JobFailureRate"})
    ),
    FaultType.WORKER_PAUSED: FaultInfo(
        Group.EASY, "worker_stopped", frozenset({"JobBacklogGrowing"})
    ),
    FaultType.BAD_INPUT_BATCH: FaultInfo(
        Group.NO_ACTION, "bad_input_data", frozenset({"ReconciliationMismatch"})
    ),
    FaultType.TRANSIENT_SPIKE: FaultInfo(Group.NO_ACTION, "transient_load", ERRORS_OR_LATENCY),
}

HELD_OUT = FaultType.LOCK_CONTENTION
