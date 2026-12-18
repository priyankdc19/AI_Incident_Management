import json
import time
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import Engine, text

from demo_app.metrics import WORKER_REGISTRY
from demo_app.worker import Worker

pytestmark = pytest.mark.usefixtures("reset_runtime_state")

VALID_CONFIG = {
    "batch_size": 10,
    "ratio_precision": 4,
    "settlement_currency": "USD",
    "lookback_quarters": 2,
}


@pytest.fixture
def worker(engine: Engine) -> Worker:
    return Worker(engine, default_concurrency=2, reconciliation_interval_seconds=60)


def _add_job(engine: Engine, job_type: str, company_id: int | None = None) -> int:
    with engine.begin() as conn:
        return int(
            conn.execute(
                text(
                    "INSERT INTO processing_jobs (job_type, company_id, status, attempts) "
                    "VALUES (:job_type, :company_id, 'queued', 0) RETURNING id"
                ),
                {"job_type": job_type, "company_id": company_id},
            ).scalar_one()
        )


def _job(engine: Engine, job_id: int) -> Any:
    with engine.connect() as conn:
        return conn.execute(
            text("SELECT status, error, result FROM processing_jobs WHERE id = :id"),
            {"id": job_id},
        ).one()


def _add_config_version(engine: Engine, config: dict[str, Any]) -> int:
    with engine.begin() as conn:
        return int(
            conn.execute(
                text(
                    "INSERT INTO worker_config_versions (config, known_good, created_by) "
                    "VALUES (CAST(:config AS jsonb), false, 'deploy') RETURNING id"
                ),
                {"config": json.dumps(config)},
            ).scalar_one()
        )


def _known_good(engine: Engine, version_id: int) -> bool:
    with engine.connect() as conn:
        return bool(
            conn.execute(
                text("SELECT known_good FROM worker_config_versions WHERE id = :id"),
                {"id": version_id},
            ).scalar_one()
        )


def _set_concurrency(engine: Engine, concurrency: int) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("INSERT INTO service_config (key, value) VALUES ('worker_concurrency', :value)"),
            {"value": str(concurrency)},
        )


def _metric(name: str, **labels: str) -> float:
    return WORKER_REGISTRY.get_sample_value(name, labels) or 0.0


def test_settlement_job_succeeds(worker: Worker, engine: Engine) -> None:
    before = _metric("jobs_processed_total", job_type="settlement")
    job_id = _add_job(engine, "settlement", company_id=1)
    assert worker.run_once(slot=0)
    assert _metric("jobs_processed_total", job_type="settlement") == before + 1
    job = _job(engine, job_id)
    assert job.status == "done"
    assert job.result["quarters"] == 4
    assert len(job.result["net_margin"].split(".")[1]) == 4
    assert job.result["settlement_currency"] == "USD"


def test_invalid_config_fails_jobs_and_is_not_marked_good(worker: Worker, engine: Engine) -> None:
    version = _add_config_version(engine, {**VALID_CONFIG, "ratio_precision": 12})
    job_id = _add_job(engine, "settlement", company_id=1)
    before = _metric("jobs_failed_total", job_type="settlement")
    worker.run_once(slot=0)
    assert _metric("jobs_failed_total", job_type="settlement") == before + 1
    job = _job(engine, job_id)
    assert job.status == "failed"
    assert job.error.startswith("JobFailedError: invalid worker configuration")
    assert job.error.endswith("ratio_precision: Input should be less than or equal to 8")
    assert not _known_good(engine, version)


def test_successful_job_marks_config_known_good(worker: Worker, engine: Engine) -> None:
    version = _add_config_version(engine, VALID_CONFIG)
    _add_job(engine, "settlement", company_id=2)
    worker.run_once(slot=0)
    assert _known_good(engine, version)


def test_concurrency_limits_active_slots(worker: Worker, engine: Engine) -> None:
    job_id = _add_job(engine, "settlement", company_id=1)
    _set_concurrency(engine, 0)
    assert not worker.run_once(slot=0)
    assert _job(engine, job_id).status == "queued"
    with engine.begin() as conn:
        conn.execute(text("UPDATE service_config SET value = '1'"))
    assert not worker.run_once(slot=1)
    assert worker.run_once(slot=0)


def test_settlement_without_records_fails(worker: Worker, engine: Engine) -> None:
    with engine.begin() as conn:
        company_id = conn.execute(
            text(
                "INSERT INTO companies (name, sector, country) "
                "VALUES ('Empty Co', 'Retail', 'US') RETURNING id"
            )
        ).scalar_one()
    try:
        job_id = _add_job(engine, "settlement", company_id=company_id)
        worker.run_once(slot=0)
        job = _job(engine, job_id)
        assert job.status == "failed"
        assert "no financial records" in job.error
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM processing_jobs"))
            conn.execute(text("DELETE FROM companies WHERE id = :id"), {"id": company_id})


@pytest.fixture
def bad_rows(engine: Engine) -> Iterator[None]:
    """An invalid row and an unmatched transfer, removed after the test."""
    yield
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM transactions WHERE account_id = 999999"))


def test_reconciliation_finds_mismatches_once(
    worker: Worker, engine: Engine, bad_rows: None
) -> None:
    first = _add_job(engine, "reconciliation")
    worker.run_once(slot=0)
    assert _job(engine, first).result["mismatches"] == 0

    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO transactions (account_id, amount, kind) VALUES "
                "(999999, -5.00, 'credit'), (999999, 20.00, 'transfer_out')"
            )
        )
    second = _add_job(engine, "reconciliation")
    before = _metric("reconciliation_mismatches_total")
    worker.run_once(slot=0)
    assert _metric("reconciliation_mismatches_total") == before + 2
    result = _job(engine, second).result
    assert result["checked"] == 2
    assert result["invalid_rows"] == 1
    assert result["transfer_imbalance"] == "20.00"
    assert result["mismatches"] == 2

    third = _add_job(engine, "reconciliation")
    worker.run_once(slot=0)
    assert _job(engine, third).result["checked"] == 0


def test_running_worker_processes_jobs_and_schedules_reconciliation(engine: Engine) -> None:
    worker = Worker(engine, default_concurrency=2, reconciliation_interval_seconds=0.2)
    job_id = _add_job(engine, "settlement", company_id=3)
    worker.start()
    try:
        deadline = time.monotonic() + 10
        while _job(engine, job_id).status != "done" and time.monotonic() < deadline:
            time.sleep(0.1)
        time.sleep(0.5)
    finally:
        worker.stop()
    assert _job(engine, job_id).status == "done"
    with engine.connect() as conn:
        reconciliations = conn.execute(
            text("SELECT count(*) FROM processing_jobs WHERE job_type = 'reconciliation'")
        ).scalar_one()
    assert reconciliations >= 1


def test_queue_depth_counts_queued_jobs(worker: Worker, engine: Engine) -> None:
    _add_job(engine, "settlement", company_id=1)
    _add_job(engine, "reconciliation")
    worker.update_queue_depth()
    assert _metric("job_queue_depth") == 2
