"""Background worker: runs settlement and reconciliation jobs from `processing_jobs`.

The worker runs MAX_CONCURRENCY slots; only the first `worker_concurrency` of them take jobs, so
concurrency can change at runtime. Each job is checked against the current worker config version;
a version under which a job succeeds is marked known good. A scheduler adds reconciliation jobs.
"""

import logging
import threading
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import Connection, Engine, Row, bindparam, insert, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import SQLAlchemyError

from demo_app.metrics import (
    JOB_QUEUE_DEPTH,
    JOBS_FAILED,
    JOBS_PROCESSED,
    RECONCILIATION_MISMATCHES,
)
from demo_app.models import ProcessingJob
from demo_app.runtime_config import WORKER_CONCURRENCY_KEY

logger = logging.getLogger(__name__)

MAX_CONCURRENCY = 8
IDLE_SECONDS = 1.0
QUEUE_DEPTH_INTERVAL_SECONDS = 5.0
RECONCILIATION_LOCK_ID = 7_301
VALID_KINDS = ("debit", "credit", "transfer_in", "transfer_out")


class WorkerConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    batch_size: int = Field(ge=1, le=500)
    ratio_precision: int = Field(ge=0, le=8)
    settlement_currency: Literal["USD", "EUR", "GBP", "CHF", "JPY"]
    lookback_quarters: int = Field(ge=1, le=20)


class JobFailedError(Exception):
    pass


def _ratio(numerator: Decimal, denominator: Decimal, precision: int) -> str:
    if denominator == 0:
        raise JobFailedError("division by zero in ratio")
    return str((numerator / denominator).quantize(Decimal(1).scaleb(-precision)))


def settle(conn: Connection, company_id: int, config: WorkerConfig) -> dict[str, Any]:
    """Compute a company's financial ratios and its balance in the settlement currency."""
    figures = conn.execute(
        text(
            """
            SELECT count(*) AS quarters, sum(revenue) AS revenue, sum(net_income) AS net_income,
                   sum(total_assets) AS assets, sum(total_liabilities) AS liabilities,
                   sum(cash) AS cash
            FROM (SELECT * FROM financial_records WHERE company_id = :company_id
                  ORDER BY period_end DESC LIMIT :quarters) recent
            """
        ),
        {"company_id": company_id, "quarters": config.lookback_quarters},
    ).one()
    if figures.quarters == 0:
        raise JobFailedError(f"no financial records for company {company_id}")
    balance = conn.execute(
        text(
            "SELECT coalesce(sum(balance), 0) FROM accounts "
            "WHERE company_id = :company_id AND currency = :currency"
        ),
        {"company_id": company_id, "currency": config.settlement_currency},
    ).scalar_one()
    precision = config.ratio_precision
    return {
        "quarters": figures.quarters,
        "net_margin": _ratio(figures.net_income, figures.revenue, precision),
        "debt_ratio": _ratio(figures.liabilities, figures.assets, precision),
        "cash_ratio": _ratio(figures.cash, figures.assets, precision),
        "settlement_currency": config.settlement_currency,
        "settlement_balance": str(balance),
    }


def reconcile(conn: Connection) -> dict[str, Any]:
    """Check transactions added since the last reconciliation: valid rows, balanced transfers."""
    conn.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": RECONCILIATION_LOCK_ID})
    watermark = conn.execute(
        text(
            "SELECT coalesce(max((result->>'watermark')::bigint), 0) FROM processing_jobs "
            "WHERE job_type = 'reconciliation' AND status = 'done'"
        )
    ).scalar_one()
    totals = conn.execute(
        text(
            """
            SELECT count(*) AS checked,
                   coalesce(max(id), :watermark) AS watermark,
                   count(*) FILTER (WHERE amount <= 0 OR kind <> ALL(:kinds)) AS invalid_rows,
                   coalesce(sum(amount) FILTER (WHERE kind = 'transfer_out'), 0)
                     - coalesce(sum(amount) FILTER (WHERE kind = 'transfer_in'), 0) AS imbalance
            FROM transactions WHERE id > :watermark
            """
        ),
        {"watermark": watermark, "kinds": list(VALID_KINDS)},
    ).one()
    mismatches = totals.invalid_rows + (1 if totals.imbalance != 0 else 0)
    return {
        "checked": totals.checked,
        "watermark": totals.watermark,
        "invalid_rows": totals.invalid_rows,
        "transfer_imbalance": str(totals.imbalance),
        "mismatches": mismatches,
    }


def _describe(exc: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}" for error in exc.errors()
    )


def _one_line(exc: Exception) -> str:
    return f"{type(exc).__name__}: " + "; ".join(str(exc).splitlines())[:480]


class Worker:
    def __init__(
        self, engine: Engine, default_concurrency: int, reconciliation_interval_seconds: float
    ) -> None:
        self._engine = engine
        self._default_concurrency = default_concurrency
        self._reconciliation_interval = reconciliation_interval_seconds
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

    def _state(self) -> tuple[int, int, dict[str, Any]]:
        """Current concurrency and current worker config version."""
        with self._engine.connect() as conn:
            concurrency = conn.execute(
                text("SELECT value FROM service_config WHERE key = :key"),
                {"key": WORKER_CONCURRENCY_KEY},
            ).scalar_one_or_none()
            version = conn.execute(
                text("SELECT id, config FROM worker_config_versions ORDER BY id DESC LIMIT 1")
            ).one()
        current = int(concurrency) if concurrency is not None else self._default_concurrency
        return current, version.id, version.config

    def run_once(self, slot: int) -> bool:
        """Claim and run one batch in this slot. Returns True if any job ran."""
        concurrency, version_id, raw_config = self._state()
        if slot >= concurrency:
            return False
        try:
            config: WorkerConfig | None = WorkerConfig.model_validate(raw_config)
            config_error: str | None = None
        except ValidationError as exc:
            config, config_error = None, _describe(exc)
        limit = config.batch_size if config else 1
        with self._engine.begin() as conn:
            jobs = conn.execute(
                text(
                    """
                    UPDATE processing_jobs
                    SET status = 'running', started_at = now(), attempts = attempts + 1,
                        config_version_id = :version
                    WHERE id IN (SELECT id FROM processing_jobs WHERE status = 'queued'
                                 ORDER BY id LIMIT :limit FOR UPDATE SKIP LOCKED)
                    RETURNING id, job_type, company_id
                    """
                ),
                {"version": version_id, "limit": limit},
            ).all()
        for job in jobs:
            self._run_job(job, version_id, config, config_error)
        return bool(jobs)

    def _run_job(
        self,
        job: Row[Any],
        version_id: int,
        config: WorkerConfig | None,
        config_error: str | None,
    ) -> None:
        try:
            if config is None:
                raise JobFailedError(f"invalid worker configuration: {config_error}")
            with self._engine.begin() as conn:
                if job.job_type == "settlement":
                    result = settle(conn, job.company_id, config)
                else:
                    result = reconcile(conn)
                conn.execute(
                    text(
                        "UPDATE processing_jobs SET status = 'done', result = :result, "
                        "finished_at = now() WHERE id = :id"
                    ).bindparams(bindparam("result", type_=JSONB)),
                    {"result": result, "id": job.id},
                )
                conn.execute(
                    text(
                        "UPDATE worker_config_versions SET known_good = true "
                        "WHERE id = :id AND NOT known_good"
                    ),
                    {"id": version_id},
                )
        except (JobFailedError, SQLAlchemyError) as exc:
            JOBS_FAILED.labels(job.job_type).inc()
            logger.warning(
                "job failed: %s",
                _one_line(exc),
                extra={"fields": {"job_id": job.id, "job_type": job.job_type}},
            )
            with self._engine.begin() as conn:
                conn.execute(
                    text(
                        "UPDATE processing_jobs SET status = 'failed', error = :error, "
                        "finished_at = now() WHERE id = :id"
                    ),
                    {"error": _one_line(exc), "id": job.id},
                )
            return
        JOBS_PROCESSED.labels(job.job_type).inc()
        fields = {"job_id": job.id, "job_type": job.job_type}
        mismatches = result.get("mismatches", 0)
        if mismatches:
            RECONCILIATION_MISMATCHES.inc(mismatches)
            logger.warning(
                "reconciliation found %s mismatches",
                mismatches,
                extra={"fields": {**fields, **result}},
            )
        else:
            logger.info("job done", extra={"fields": fields})

    def update_queue_depth(self) -> None:
        with self._engine.connect() as conn:
            depth = conn.execute(
                text("SELECT count(*) FROM processing_jobs WHERE status = 'queued'")
            ).scalar_one()
        JOB_QUEUE_DEPTH.set(depth)

    def enqueue_reconciliation(self) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                insert(ProcessingJob).values(job_type="reconciliation", status="queued", attempts=0)
            )

    def _run_slot(self, slot: int) -> None:
        worked = False
        while not self._stop.wait(0 if worked else IDLE_SECONDS):
            try:
                worked = self.run_once(slot)
            except Exception:
                # A worker slot must survive database hiccups; the error is logged and retried.
                logger.exception("worker slot %s failed", slot)
                worked = False

    def _run_scheduler(self) -> None:
        while not self._stop.wait(self._reconciliation_interval):
            try:
                self.enqueue_reconciliation()
            except Exception:
                logger.exception("could not enqueue reconciliation job")

    def _run_queue_depth(self) -> None:
        while not self._stop.wait(QUEUE_DEPTH_INTERVAL_SECONDS):
            try:
                self.update_queue_depth()
            except SQLAlchemyError:
                logger.warning("could not read queue depth", exc_info=True)

    def start(self) -> None:
        self._threads = [
            threading.Thread(
                target=self._run_slot, args=(slot,), name=f"worker-{slot}", daemon=True
            )
            for slot in range(MAX_CONCURRENCY)
        ]
        self._threads += [
            threading.Thread(target=self._run_scheduler, name="scheduler", daemon=True),
            threading.Thread(target=self._run_queue_depth, name="queue-depth", daemon=True),
        ]
        for thread in self._threads:
            thread.start()

    def stop(self) -> None:
        self._stop.set()
        for thread in self._threads:
            thread.join(timeout=10)

    def wait(self) -> None:
        self._stop.wait()
