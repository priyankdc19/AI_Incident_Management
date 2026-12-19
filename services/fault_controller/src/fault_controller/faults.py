"""The fault catalog: how each fault breaks System A, how it is undone, and its expected answer.

Variant parameters are drawn from a seed, so a run can be reproduced. Every fault records the values
it replaces (`previous`) and restores them on revert, including the setting its correct fix changes,
so the next run starts from the same healthy baseline.
"""

import random
from abc import ABC, abstractmethod
from enum import StrEnum
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field

from demo_app.models import TRANSACTIONS_INDEX
from demo_app.runtime_config import (
    CONCURRENCY_LIMIT_KEY,
    CONNECTION_REUSE_FLAG,
    FX_CACHED_RATES_FLAG,
    FX_ROUNDING_V2_FLAG,
    WORKER_CONCURRENCY_KEY,
)
from fault_controller.targets import Targets

API_SERVICE = "demo-api"
# Neutral author for worker config versions the controller writes.
CONFIG_AUTHOR = "config-sync"


class FaultType(StrEnum):
    API_DOWN = "api_down"
    API_CONCURRENCY_LIMIT_TOO_LOW = "api_concurrency_limit_too_low"
    DB_CONNECTION_LEAK = "db_connection_leak"
    MISSING_INDEX = "missing_index"
    FX_PROVIDER_SLOW = "fx_provider_slow"
    BAD_FEATURE_FLAG = "bad_feature_flag"
    WORKER_BAD_CONFIG = "worker_bad_config"
    WORKER_PAUSED = "worker_paused"


class Proposal(BaseModel):
    """A remediation catalog action and its arguments."""

    action: str
    params: dict[str, Any] = Field(default_factory=dict)


class Expected(BaseModel):
    root_cause: str
    proposal: Proposal


class NoParams(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LimitParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    limit: int = Field(ge=2, le=4)


class FxDelayParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    delay_seconds: float = Field(ge=2.0, le=9.0)


BrokenField = Literal["batch_size", "ratio_precision", "settlement_currency", "lookback_quarters"]
# Each value fails the worker's config validation.
BROKEN_VALUES: dict[str, Any] = {
    "batch_size": 0,
    "ratio_precision": 12,
    "settlement_currency": "XAU",
    "lookback_quarters": 0,
}


class WorkerConfigParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    broken_field: BrokenField


class Fault(ABC):
    params_model: ClassVar[type[BaseModel]] = NoParams

    def draw(self, rng: random.Random) -> dict[str, Any]:
        """Variant parameters for this run."""
        return {}

    def params(self, seed: int, overrides: dict[str, Any] | None) -> dict[str, Any]:
        drawn = self.draw(random.Random(seed))  # noqa: S311 - reproducible variants, not security
        drawn.update(overrides or {})
        return self.params_model.model_validate(drawn).model_dump()

    @abstractmethod
    def capture(self, targets: Targets) -> dict[str, Any]:
        """Read the values inject will replace."""

    @abstractmethod
    def apply(self, targets: Targets, params: dict[str, Any]) -> None: ...

    @abstractmethod
    def restore(self, targets: Targets, previous: dict[str, Any]) -> None:
        """Undo the fault. Safe to call when it is already undone."""

    @abstractmethod
    def expected(self, params: dict[str, Any], targets: Targets) -> Expected: ...


class ApiDown(Fault):
    def capture(self, targets: Targets) -> dict[str, Any]:
        return {}

    def apply(self, targets: Targets, params: dict[str, Any]) -> None:
        targets.docker.stop(API_SERVICE)

    def restore(self, targets: Targets, previous: dict[str, Any]) -> None:
        targets.docker.start(API_SERVICE)

    def expected(self, params: dict[str, Any], targets: Targets) -> Expected:
        return Expected(
            root_cause="The API service is not running.",
            proposal=Proposal(action="restart_service", params={"service": "api"}),
        )


class ApiConcurrencyLimitTooLow(Fault):
    params_model = LimitParams

    def draw(self, rng: random.Random) -> dict[str, Any]:
        return {"limit": rng.randint(2, 4)}

    def capture(self, targets: Targets) -> dict[str, Any]:
        return {CONCURRENCY_LIMIT_KEY: targets.demo_db.service_value(CONCURRENCY_LIMIT_KEY)}

    def apply(self, targets: Targets, params: dict[str, Any]) -> None:
        targets.demo_db.set_service_value(CONCURRENCY_LIMIT_KEY, str(params["limit"]))

    def restore(self, targets: Targets, previous: dict[str, Any]) -> None:
        targets.demo_db.set_service_value(CONCURRENCY_LIMIT_KEY, previous[CONCURRENCY_LIMIT_KEY])

    def expected(self, params: dict[str, Any], targets: Targets) -> Expected:
        return Expected(
            root_cause=(
                f"The API's limit on requests in progress is set too low for the traffic "
                f"(limit {params['limit']}), so it rejects requests it could serve."
            ),
            proposal=Proposal(
                action="set_api_concurrency_limit",
                params={"limit": targets.healthy_concurrency_limit},
            ),
        )


class FlagFault(Fault):
    """Turns on a flag whose code path misbehaves."""

    flag: ClassVar[str]
    root_cause: ClassVar[str]

    def capture(self, targets: Targets) -> dict[str, Any]:
        return {self.flag: targets.demo_db.flag(self.flag)}

    def apply(self, targets: Targets, params: dict[str, Any]) -> None:
        targets.demo_db.set_flag(self.flag, True)

    def restore(self, targets: Targets, previous: dict[str, Any]) -> None:
        targets.demo_db.set_flag(self.flag, previous[self.flag])

    def expected(self, params: dict[str, Any], targets: Targets) -> Expected:
        return Expected(
            root_cause=self.root_cause,
            proposal=Proposal(
                action="set_feature_flag", params={"name": self.flag, "enabled": False}
            ),
        )


class DbConnectionLeak(FlagFault):
    flag = CONNECTION_REUSE_FLAG
    root_cause = (
        f"Feature flag {CONNECTION_REUSE_FLAG} enables a code path that keeps database "
        "connections, so the API pool runs out."
    )


class BadFeatureFlag(FlagFault):
    flag = FX_ROUNDING_V2_FLAG
    root_cause = (
        f"Feature flag {FX_ROUNDING_V2_FLAG} enables rounding rules that lack some currencies, "
        "so FX quotes for them fail."
    )


class MissingIndex(Fault):
    index = TRANSACTIONS_INDEX

    def capture(self, targets: Targets) -> dict[str, Any]:
        return {"index_existed": targets.demo_db.index_exists(self.index)}

    def apply(self, targets: Targets, params: dict[str, Any]) -> None:
        targets.demo_db.drop_index(self.index)

    def restore(self, targets: Targets, previous: dict[str, Any]) -> None:
        if previous["index_existed"]:
            targets.demo_db.create_index(self.index)

    def expected(self, params: dict[str, Any], targets: Targets) -> Expected:
        return Expected(
            root_cause=f"Index {self.index} is missing, so transaction reads scan the table.",
            proposal=Proposal(action="recreate_index", params={"name": self.index}),
        )


class FxProviderSlow(Fault):
    params_model = FxDelayParams

    def draw(self, rng: random.Random) -> dict[str, Any]:
        return {"delay_seconds": rng.randint(4, 18) / 2}

    def capture(self, targets: Targets) -> dict[str, Any]:
        return {
            "fx_control": targets.fx.read(),
            FX_CACHED_RATES_FLAG: targets.demo_db.flag(FX_CACHED_RATES_FLAG),
        }

    def apply(self, targets: Targets, params: dict[str, Any]) -> None:
        error_rate = targets.fx.read()["error_rate"]
        targets.fx.write(params["delay_seconds"], error_rate)

    def restore(self, targets: Targets, previous: dict[str, Any]) -> None:
        control = previous["fx_control"]
        targets.fx.write(control["delay_seconds"], control["error_rate"])
        targets.demo_db.set_flag(FX_CACHED_RATES_FLAG, previous[FX_CACHED_RATES_FLAG])

    def expected(self, params: dict[str, Any], targets: Targets) -> Expected:
        return Expected(
            root_cause=(
                f"The external FX rate provider responds slowly "
                f"({params['delay_seconds']} s per request)."
            ),
            proposal=Proposal(
                action="set_feature_flag", params={"name": FX_CACHED_RATES_FLAG, "enabled": True}
            ),
        )


class WorkerBadConfig(Fault):
    params_model = WorkerConfigParams

    def draw(self, rng: random.Random) -> dict[str, Any]:
        return {"broken_field": rng.choice(sorted(BROKEN_VALUES))}

    def capture(self, targets: Targets) -> dict[str, Any]:
        return {"worker_config": targets.demo_db.worker_config()["config"]}

    def apply(self, targets: Targets, params: dict[str, Any]) -> None:
        config = dict(targets.demo_db.worker_config()["config"])
        config[params["broken_field"]] = BROKEN_VALUES[params["broken_field"]]
        targets.demo_db.add_worker_config(config, known_good=False, created_by=CONFIG_AUTHOR)

    def restore(self, targets: Targets, previous: dict[str, Any]) -> None:
        if targets.demo_db.worker_config()["config"] != previous["worker_config"]:
            targets.demo_db.add_worker_config(
                previous["worker_config"], known_good=True, created_by=CONFIG_AUTHOR
            )

    def expected(self, params: dict[str, Any], targets: Targets) -> Expected:
        return Expected(
            root_cause=(
                f"The current worker config version has an invalid {params['broken_field']}, "
                "so every job fails validation."
            ),
            proposal=Proposal(action="restore_worker_config"),
        )


class WorkerPaused(Fault):
    def capture(self, targets: Targets) -> dict[str, Any]:
        return {WORKER_CONCURRENCY_KEY: targets.demo_db.service_value(WORKER_CONCURRENCY_KEY)}

    def apply(self, targets: Targets, params: dict[str, Any]) -> None:
        targets.demo_db.set_service_value(WORKER_CONCURRENCY_KEY, "0")

    def restore(self, targets: Targets, previous: dict[str, Any]) -> None:
        targets.demo_db.set_service_value(WORKER_CONCURRENCY_KEY, previous[WORKER_CONCURRENCY_KEY])

    def expected(self, params: dict[str, Any], targets: Targets) -> Expected:
        return Expected(
            root_cause="Worker concurrency is 0, so no jobs are taken and the queue grows.",
            proposal=Proposal(
                action="set_worker_concurrency",
                params={"concurrency": targets.healthy_worker_concurrency},
            ),
        )


FAULTS: dict[FaultType, Fault] = {
    FaultType.API_DOWN: ApiDown(),
    FaultType.API_CONCURRENCY_LIMIT_TOO_LOW: ApiConcurrencyLimitTooLow(),
    FaultType.DB_CONNECTION_LEAK: DbConnectionLeak(),
    FaultType.MISSING_INDEX: MissingIndex(),
    FaultType.FX_PROVIDER_SLOW: FxProviderSlow(),
    FaultType.BAD_FEATURE_FLAG: BadFeatureFlag(),
    FaultType.WORKER_BAD_CONFIG: WorkerBadConfig(),
    FaultType.WORKER_PAUSED: WorkerPaused(),
}
