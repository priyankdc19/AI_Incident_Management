"""Ground truth access is enforced by Postgres grants: IncidentPilot's role is denied."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from incident_catalog import Proposal
from psycopg.errors import InsufficientPrivilege
from sqlalchemy import URL, Engine, create_engine, text
from sqlalchemy.exc import IntegrityError, ProgrammingError

from fault_controller.faults import FaultType
from fault_controller.ground_truth import FaultRun, RunStatus, RunStore, setup_database
from fault_controller.settings import Settings


def _engine_as(settings: Settings, user: str, password: str) -> Engine:
    url = URL.create(
        "postgresql+psycopg",
        username=user,
        password=password,
        host=settings.postgres_host,
        port=settings.postgres_port,
        database=settings.ground_truth_db_name,
    )
    return create_engine(url)


def _run(status: RunStatus = RunStatus.ACTIVE) -> FaultRun:
    now = datetime.now(UTC)
    return FaultRun(
        run_id=uuid4(),
        fault_type=FaultType.WORKER_PAUSED,
        seed=1,
        params={},
        noise_seed=None,
        previous={},
        started_at=now,
        ended_at=None,
        expires_at=now + timedelta(minutes=15),
        expected_root_cause="cause",
        expected_proposal=Proposal(action="set_worker_concurrency", params={"concurrency": 2}),
        status=status,
    )


def test_incidentpilot_role_is_denied(settings: Settings, store: RunStore) -> None:
    store.insert(_run())
    engine = _engine_as(settings, settings.incidentpilot_db_user, "test-incidentpilot-pw")
    with engine.connect() as conn, pytest.raises(ProgrammingError) as error:
        conn.execute(text("SELECT * FROM ground_truth.fault_runs"))
    assert isinstance(error.value.orig, InsufficientPrivilege)
    engine.dispose()


def test_incidentpilot_role_owns_the_workflow_schema(settings: Settings) -> None:
    engine = _engine_as(settings, settings.incidentpilot_db_user, "test-incidentpilot-pw")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE workflow.probe (id int)"))
        conn.execute(text("DROP TABLE workflow.probe"))
    engine.dispose()


def test_eval_runner_can_read_but_not_write(settings: Settings, store: RunStore) -> None:
    store.insert(_run())
    engine = _engine_as(settings, settings.eval_runner_db_user, "test-eval-pw")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM ground_truth.fault_runs")).scalar() == 1
        with pytest.raises(ProgrammingError) as error:
            conn.execute(text("DELETE FROM ground_truth.fault_runs"))
    assert isinstance(error.value.orig, InsufficientPrivilege)
    engine.dispose()


def test_only_one_run_can_be_active(store: RunStore) -> None:
    store.insert(_run())
    store.insert(_run(RunStatus.REVERTED))
    with pytest.raises(IntegrityError):
        store.insert(_run())


def test_setup_can_run_again(settings: Settings, store: RunStore) -> None:
    store.insert(_run())
    setup_database(settings)
    assert len(store.active()) == 1
