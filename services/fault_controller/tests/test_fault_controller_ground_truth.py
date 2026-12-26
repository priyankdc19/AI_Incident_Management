"""Ground truth access is enforced by Postgres grants: IncidentPilot's role is denied."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from incident_catalog import Proposal
from psycopg.errors import InsufficientPrivilege
from sqlalchemy import URL, Connection, Engine, create_engine, text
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


def _audit_row(conn: Connection) -> None:
    conn.execute(
        text(
            "INSERT INTO audit.events (source, actor, action, outcome) "
            "VALUES ('replay', 'agent:investigation', 'tool_call', 'ok')"
        )
    )


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE audit.events SET outcome = 'error'",
        "DELETE FROM audit.events",
        "TRUNCATE audit.events",
        "DROP TABLE audit.events",
        "ALTER TABLE audit.events DISABLE TRIGGER events_append_only",
    ],
)
def test_incidentpilot_role_may_add_audit_rows_but_never_change_them(
    settings: Settings, statement: str
) -> None:
    engine = _engine_as(settings, settings.incidentpilot_db_user, "test-incidentpilot-pw")
    with engine.begin() as conn:
        _audit_row(conn)
        assert conn.execute(text("SELECT count(*) FROM audit.events")).scalar()
    with engine.connect() as conn, pytest.raises(ProgrammingError) as error:
        conn.execute(text(statement))
    assert isinstance(error.value.orig, InsufficientPrivilege)
    engine.dispose()


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE audit.events SET outcome = 'error'",
        "DELETE FROM audit.events",
        "TRUNCATE audit.events",
    ],
)
def test_the_audit_log_is_append_only_even_for_the_admin(
    ground_truth_engine: Engine, statement: str
) -> None:
    with ground_truth_engine.begin() as conn:
        _audit_row(conn)
    with (
        ground_truth_engine.connect() as conn,
        pytest.raises(ProgrammingError, match="append-only"),
    ):
        conn.execute(text(statement))


def test_incidentpilot_role_cannot_grant_itself_more_on_the_audit_log(settings: Settings) -> None:
    engine = _engine_as(settings, settings.incidentpilot_db_user, "test-incidentpilot-pw")
    with engine.connect() as conn:
        # Postgres only warns when a non-owner grants; the privilege must still be missing.
        conn.execute(text("GRANT UPDATE, DELETE ON audit.events TO PUBLIC"))
        allowed = text("SELECT has_table_privilege('audit.events', :privilege)")
        assert not conn.execute(allowed, {"privilege": "UPDATE"}).scalar()
        assert not conn.execute(allowed, {"privilege": "DELETE"}).scalar()
    engine.dispose()


def test_eval_runner_can_read_the_audit_log_only(settings: Settings) -> None:
    engine = _engine_as(settings, settings.eval_runner_db_user, "test-eval-pw")
    with engine.connect() as conn:
        conn.execute(text("SELECT count(*) FROM audit.events"))
        with pytest.raises(ProgrammingError) as error:
            _audit_row(conn)
    assert isinstance(error.value.orig, InsufficientPrivilege)
    engine.dispose()
