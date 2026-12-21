from collections import Counter
from pathlib import Path

from incident_datasets.plan import (
    HELD_OUT_TEST_RUNS,
    REGULAR_SIZES,
    Split,
    full_plan,
    pilot_plan,
    read_plan,
    write_plan,
)

from fault_controller.faults import FaultType

LOCK = FaultType.LOCK_CONTENTION


def test_pilot_has_two_runs_per_fault_outside_every_split() -> None:
    plan = pilot_plan()
    assert Counter(row.fault_type for row in plan) == dict.fromkeys(FaultType, 2)
    assert {row.split for row in plan} == {Split.PILOT}


def test_full_plan_sizes_match_docs() -> None:
    plan = full_plan()
    assert len(plan) == 234
    counts = Counter((row.fault_type, row.split) for row in plan)
    for fault in FaultType:
        if fault is LOCK:
            continue
        for split, size in REGULAR_SIZES.items():
            assert counts[fault, split] == size
    assert counts[LOCK, Split.TEST] == HELD_OUT_TEST_RUNS
    assert Counter(row.split for row in plan) == {
        Split.HISTORY: 77,
        Split.DEV: 55,
        Split.VALIDATION: 44,
        Split.TEST: 58,
    }


def test_held_out_fault_only_in_test() -> None:
    assert {row.split for row in full_plan() if row.fault_type is LOCK} == {Split.TEST}


def test_no_seed_is_used_twice_in_or_across_plans() -> None:
    seeds = [seed for row in pilot_plan() + full_plan() for seed in (row.seed, row.noise_seed)]
    assert len(seeds) == len(set(seeds))


def test_plan_is_reproducible_and_shuffled() -> None:
    plan = full_plan()
    assert plan == full_plan()
    assert [row.row for row in plan] == list(range(len(plan)))
    first_faults = [row.fault_type for row in plan[:12]]
    assert len(set(first_faults)) > 3  # not grouped by fault


def test_plan_round_trips_through_jsonl(tmp_path: Path) -> None:
    path = tmp_path / "labels" / "plan.jsonl"
    write_plan(pilot_plan(), path)
    assert read_plan(path) == pilot_plan()
