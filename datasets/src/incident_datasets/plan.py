"""The campaign plan: each row is a seed group with its fault, seeds and split, fixed in advance.

Splits are assigned here, not after recording, so a retried row keeps its seeds and its split and no
seeds can cross splits (docs/DATASETS.md 5.2). Row order is shuffled so the time of day says nothing
about the answer.
"""

import random
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from fault_controller.faults import FaultType
from incident_datasets.faults import HELD_OUT


class Split(StrEnum):
    PILOT = "pilot"
    HISTORY = "history"
    DEV = "dev"
    VALIDATION = "validation"
    TEST = "test"


# Runs per regular fault in each split, and lock_contention runs (test only).
REGULAR_SIZES = {Split.HISTORY: 7, Split.DEV: 5, Split.VALIDATION: 4, Split.TEST: 4}
HELD_OUT_TEST_RUNS = 14
PILOT_RUNS_PER_FAULT = 2
PILOT_PLAN_SEED = 3200
FULL_PLAN_SEED = 3400
SEED_LIMIT = 2**31


class PlanRow(BaseModel):
    model_config = ConfigDict(frozen=True)

    row: int
    fault_type: FaultType
    seed: int
    noise_seed: int
    split: Split


def _rows(pairs: list[tuple[FaultType, Split]], plan_seed: int) -> list[PlanRow]:
    rng = random.Random(plan_seed)  # noqa: S311 - reproducible plan, not cryptography
    rng.shuffle(pairs)
    seeds = rng.sample(range(SEED_LIMIT), 2 * len(pairs))  # distinct, so no seed repeats anywhere
    return [
        PlanRow(
            row=index,
            fault_type=fault,
            seed=seeds[2 * index],
            noise_seed=seeds[2 * index + 1],
            split=split,
        )
        for index, (fault, split) in enumerate(pairs)
    ]


def pilot_plan() -> list[PlanRow]:
    pairs = [(fault, Split.PILOT) for fault in FaultType for _ in range(PILOT_RUNS_PER_FAULT)]
    return _rows(pairs, PILOT_PLAN_SEED)


def full_plan() -> list[PlanRow]:
    pairs = [
        (fault, split)
        for fault in FaultType
        if fault is not HELD_OUT
        for split, count in REGULAR_SIZES.items()
        for _ in range(count)
    ]
    pairs += [(HELD_OUT, Split.TEST)] * HELD_OUT_TEST_RUNS
    return _rows(pairs, FULL_PLAN_SEED)


def write_plan(rows: list[PlanRow], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(row.model_dump_json() + "\n" for row in rows), encoding="utf-8")


def read_plan(path: Path) -> list[PlanRow]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [PlanRow.model_validate_json(line) for line in lines if line]
