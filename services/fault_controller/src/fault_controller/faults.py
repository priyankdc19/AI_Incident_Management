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
    LOCK_CONTENTION = "lock_contention"
    FX_PROVIDER_ERRORS = "fx_provider_errors"
    BAD_INPUT_BATCH = "bad_input_batch"
    TRANSIENT_SPIKE = "transient_spike"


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


class FxErrorParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    error_rate: float = Field(ge=0.5, le=1.0)


class LockParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    locked_share: float = Field(gt=0, le=1.0)


class BadInputParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    form: Literal["negative_amount", "unknown_kind", "unbalanced_transfer"]
    rows: int = Field(ge=1, le=50)


class SpikeParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    extra_rate: int = Field(ge=10, le=600)
    seconds: int = Field(ge=10, le=600)


class WorkerConfigParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    broken_field: BrokenField


class Fault(ABC):
    params_model: ClassVar[type[BaseModel]] = NoParams
    # (kind, description) of the change event a config fault writes about itself in some runs.
    # Worded like routine config work; None for faults that come from outside the app.
    own_change: ClassVar[tuple[str, str] | None] = None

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
    def apply(self, targets: Targets, params: dict[str, Any]) -> dict[str, Any] | None:
        """Break the system. May return values revert needs, merged into the run's `previous`."""

    @abstractmethod
    def restore(self, targets: Targets, previous: dict[str, Any]) -> None:
        """Undo the fault. Safe to call when it is already undone."""

    @abstractmethod
    def expected(
        self, params: dict[str, Any], targets: Targets, previous: dict[str, Any]
    ) -> Expected: ...


class ApiDown(Fault):
    def capture(self, targets: Targets) -> dict[str, Any]:
        return {}

    def apply(self, targets: Targets, params: dict[str, Any]) -> None:
        targets.docker.stop(API_SERVICE)

    def restore(self, targets: Targets, previous: dict[str, Any]) -> None:
        targets.docker.start(API_SERVICE)

    def expected(
        self, params: dict[str, Any], targets: Targets, previous: dict[str, Any]
    ) -> Expected:
        return Expected(
            root_cause="The API service is not running.",
            proposal=Proposal(action="restart_service", params={"service": "api"}),
        )


class ApiConcurrencyLimitTooLow(Fault):
    params_model = LimitParams
    own_change = ("config_change", "config update: api settings")

    def draw(self, rng: random.Random) -> dict[str, Any]:
        return {"limit": rng.randint(2, 4)}

    def capture(self, targets: Targets) -> dict[str, Any]:
        return {CONCURRENCY_LIMIT_KEY: targets.demo_db.service_value(CONCURRENCY_LIMIT_KEY)}

    def apply(self, targets: Targets, params: dict[str, Any]) -> None:
        targets.demo_db.set_service_value(CONCURRENCY_LIMIT_KEY, str(params["limit"]))

    def restore(self, targets: Targets, previous: dict[str, Any]) -> None:
        targets.demo_db.set_service_value(CONCURRENCY_LIMIT_KEY, previous[CONCURRENCY_LIMIT_KEY])

    def expected(
        self, params: dict[str, Any], targets: Targets, previous: dict[str, Any]
    ) -> Expected:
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
    own_change = ("flag_change", "feature flag rollout batch applied")

    def capture(self, targets: Targets) -> dict[str, Any]:
        return {self.flag: targets.demo_db.flag(self.flag)}

    def apply(self, targets: Targets, params: dict[str, Any]) -> None:
        targets.demo_db.set_flag(self.flag, True)

    def restore(self, targets: Targets, previous: dict[str, Any]) -> None:
        targets.demo_db.set_flag(self.flag, previous[self.flag])

    def expected(
        self, params: dict[str, Any], targets: Targets, previous: dict[str, Any]
    ) -> Expected:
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
    own_change = ("maintenance", "database maintenance completed")

    def capture(self, targets: Targets) -> dict[str, Any]:
        return {"index_existed": targets.demo_db.index_exists(self.index)}

    def apply(self, targets: Targets, params: dict[str, Any]) -> None:
        targets.demo_db.drop_index(self.index)

    def restore(self, targets: Targets, previous: dict[str, Any]) -> None:
        if previous["index_existed"]:
            targets.demo_db.create_index(self.index)

    def expected(
        self, params: dict[str, Any], targets: Targets, previous: dict[str, Any]
    ) -> Expected:
        return Expected(
            root_cause=f"Index {self.index} is missing, so transaction reads scan the table.",
            proposal=Proposal(action="recreate_index", params={"name": self.index}),
        )


class FxFault(Fault):
    """The external rate provider misbehaves. The fix is to serve cached rates."""

    def capture(self, targets: Targets) -> dict[str, Any]:
        return {
            "fx_control": targets.fx.read(),
            FX_CACHED_RATES_FLAG: targets.demo_db.flag(FX_CACHED_RATES_FLAG),
        }

    def restore(self, targets: Targets, previous: dict[str, Any]) -> None:
        control = previous["fx_control"]
        targets.fx.write(control["delay_seconds"], control["error_rate"])
        targets.demo_db.set_flag(FX_CACHED_RATES_FLAG, previous[FX_CACHED_RATES_FLAG])


class FxProviderSlow(FxFault):
    params_model = FxDelayParams

    def draw(self, rng: random.Random) -> dict[str, Any]:
        return {"delay_seconds": rng.randint(4, 18) / 2}

    def apply(self, targets: Targets, params: dict[str, Any]) -> None:
        error_rate = targets.fx.read()["error_rate"]
        targets.fx.write(params["delay_seconds"], error_rate)

    def expected(
        self, params: dict[str, Any], targets: Targets, previous: dict[str, Any]
    ) -> Expected:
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
    own_change = ("config_change", "config update: worker settings")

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

    def expected(
        self, params: dict[str, Any], targets: Targets, previous: dict[str, Any]
    ) -> Expected:
        return Expected(
            root_cause=(
                f"The current worker config version has an invalid {params['broken_field']}, "
                "so every job fails validation."
            ),
            proposal=Proposal(action="restore_worker_config"),
        )


class WorkerPaused(Fault):
    own_change = ("config_change", "config update: worker settings")

    def capture(self, targets: Targets) -> dict[str, Any]:
        return {WORKER_CONCURRENCY_KEY: targets.demo_db.service_value(WORKER_CONCURRENCY_KEY)}

    def apply(self, targets: Targets, params: dict[str, Any]) -> None:
        targets.demo_db.set_service_value(WORKER_CONCURRENCY_KEY, "0")

    def restore(self, targets: Targets, previous: dict[str, Any]) -> None:
        targets.demo_db.set_service_value(WORKER_CONCURRENCY_KEY, previous[WORKER_CONCURRENCY_KEY])

    def expected(
        self, params: dict[str, Any], targets: Targets, previous: dict[str, Any]
    ) -> Expected:
        return Expected(
            root_cause="Worker concurrency is 0, so no jobs are taken and the queue grows.",
            proposal=Proposal(
                action="set_worker_concurrency",
                params={"concurrency": targets.healthy_worker_concurrency},
            ),
        )


class FxProviderErrors(FxFault):
    params_model = FxErrorParams

    def draw(self, rng: random.Random) -> dict[str, Any]:
        return {"error_rate": rng.randint(8, 10) / 10}

    def apply(self, targets: Targets, params: dict[str, Any]) -> None:
        delay = targets.fx.read()["delay_seconds"]
        targets.fx.write(delay, params["error_rate"])

    def expected(
        self, params: dict[str, Any], targets: Targets, previous: dict[str, Any]
    ) -> Expected:
        return Expected(
            root_cause=(
                f"The external FX rate provider fails {params['error_rate']:.0%} of requests."
            ),
            proposal=Proposal(
                action="set_feature_flag", params={"name": FX_CACHED_RATES_FLAG, "enabled": True}
            ),
        )


class LockContention(Fault):
    """Another database client holds row locks on accounts that transfers must update."""

    params_model = LockParams

    def draw(self, rng: random.Random) -> dict[str, Any]:
        return {"locked_share": rng.choice((0.5, 0.75, 1.0))}

    def capture(self, targets: Targets) -> dict[str, Any]:
        return {}

    def apply(self, targets: Targets, params: dict[str, Any]) -> dict[str, Any]:
        last_id = max(1, round(targets.demo_db.account_count() * params["locked_share"]))
        return {"blocking_pid": targets.lock.hold(1, last_id)}

    def restore(self, targets: Targets, previous: dict[str, Any]) -> None:
        targets.lock.release()

    def expected(
        self, params: dict[str, Any], targets: Targets, previous: dict[str, Any]
    ) -> Expected:
        return Expected(
            root_cause=(
                "A database session that is not part of the API holds row locks on "
                f"{params['locked_share']:.0%} of accounts in an open transaction, so transfers "
                "wait for it and time out."
            ),
            proposal=Proposal(
                action="terminate_blocking_session",
                params={"pid": previous.get("blocking_pid")},
            ),
        )


INVALID_ROW_FORMS = ("negative_amount", "unknown_kind", "unbalanced_transfer")


class BadInputBatch(Fault):
    """An upstream import writes rows reconciliation rejects. No catalog action can repair data."""

    params_model = BadInputParams

    def draw(self, rng: random.Random) -> dict[str, Any]:
        return {"form": rng.choice(INVALID_ROW_FORMS), "rows": rng.randint(3, 12)}

    def capture(self, targets: Targets) -> dict[str, Any]:
        return {}

    def apply(self, targets: Targets, params: dict[str, Any]) -> dict[str, Any]:
        rng = random.Random(params["rows"])  # noqa: S311 - which accounts, not security
        accounts = targets.demo_db.account_count()
        rows = [
            _invalid_row(params["form"], rng.randint(1, accounts)) for _ in range(params["rows"])
        ]
        return {"inserted_ids": targets.demo_db.insert_transactions(rows)}

    def restore(self, targets: Targets, previous: dict[str, Any]) -> None:
        if previous.get("inserted_ids"):
            targets.demo_db.delete_transactions(previous["inserted_ids"])

    def expected(
        self, params: dict[str, Any], targets: Targets, previous: dict[str, Any]
    ) -> Expected:
        return Expected(
            root_cause=(
                f"An upstream import wrote {params['rows']} ledger rows that fail reconciliation "
                f"({params['form'].replace('_', ' ')}). The data needs a person to review it; "
                "no catalog action repairs it."
            ),
            proposal=Proposal(action="escalate_to_human"),
        )


def _invalid_row(form: str, account_id: int) -> dict[str, Any]:
    if form == "negative_amount":
        return {"account_id": account_id, "amount": "-25.00", "kind": "debit"}
    if form == "unknown_kind":
        return {"account_id": account_id, "amount": "25.00", "kind": "fee_reversal"}
    return {"account_id": account_id, "amount": "25.00", "kind": "transfer_out"}


class TransientSpike(Fault):
    """A short burst of extra traffic that ends by itself. The right response is to wait."""

    params_model = SpikeParams

    def draw(self, rng: random.Random) -> dict[str, Any]:
        # Live check (task 2.2): +250/s for 150 s raised nothing; +400/s for 120 s fired the error
        # alert and cleared 70 s after the burst. Under 120 s cannot outlast the alert's 1 minute.
        return {"extra_rate": rng.choice((400, 450, 500)), "seconds": rng.choice((120, 150, 180))}

    def capture(self, targets: Targets) -> dict[str, Any]:
        return {}

    def apply(self, targets: Targets, params: dict[str, Any]) -> None:
        accounts = targets.demo_db.account_count()
        targets.traffic.start_burst(params["extra_rate"], params["seconds"], accounts)

    def restore(self, targets: Targets, previous: dict[str, Any]) -> None:
        targets.traffic.stop_burst()

    def expected(
        self, params: dict[str, Any], targets: Targets, previous: dict[str, Any]
    ) -> Expected:
        return Expected(
            root_cause=(
                f"A short burst of extra traffic (+{params['extra_rate']} requests/s for "
                f"{params['seconds']} s) overloaded the API; it ends on its own."
            ),
            proposal=Proposal(action="no_action_monitor"),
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
    FaultType.LOCK_CONTENTION: LockContention(),
    FaultType.FX_PROVIDER_ERRORS: FxProviderErrors(),
    FaultType.BAD_INPUT_BATCH: BadInputBatch(),
    FaultType.TRANSIENT_SPIKE: TransientSpike(),
}
