"""The closed list of root-cause codes a diagnosis chooses from (docs/DATASETS.md 4.1).

A code names a category of cause in plain operational words, not a fault run. The list is the
answer menu, the same on every incident, so it says nothing about any one incident (decision 68).
"""

from typing import Literal, get_args

RootCauseCode = Literal[
    "service_down",
    "concurrency_limit_too_low",
    "connection_leak",
    "missing_index",
    "blocking_session",
    "dependency_slow",
    "dependency_errors",
    "faulty_feature_flag",
    "worker_config_invalid",
    "worker_stopped",
    "bad_input_data",
    "transient_load",
    "unknown",
]
ROOT_CAUSE_CODES: tuple[str, ...] = get_args(RootCauseCode)
