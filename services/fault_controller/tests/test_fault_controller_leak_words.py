"""No text IncidentPilot can see names a fault, the act of injecting, or a cause.

Agent-visible text: change events, flag names and descriptions, worker config authors, session and
role names in pg_stat_activity, ledger rows, alert rules, and anything the demo app can log, which
includes the code lines a stack trace shows. Docstrings and comments never reach a log.
"""

import ast
import random
from pathlib import Path

import pytest
from incident_catalog import ROOT_CAUSE_CODES
from sqlalchemy import Engine, text

from demo_app.seed import FEATURE_FLAGS
from fault_controller import noise_text
from fault_controller.controller import FaultController, InjectRequest
from fault_controller.faults import CONFIG_AUTHOR, FAULTS, FaultType
from fault_controller.leak_words import leaks
from fault_controller.noise import ACTIONS, NoiseGenerator
from fault_controller.settings import Settings
from fault_controller.targets import (
    DEMO_DB_APPLICATION_NAME,
    IMPORT_APPLICATION_NAME,
    LOCK_APPLICATION_NAME,
    Targets,
)

ROOT = Path(__file__).resolve().parents[3]


def _code_text(path: Path) -> list[str]:
    """String constants (not docstrings) and identifiers in one source file."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docstrings = {
        id(node.body[0].value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
        and node.body
        and isinstance(node.body[0], ast.Expr)
        and isinstance(node.body[0].value, ast.Constant)
    }
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if id(node) not in docstrings:
                found.append(node.value)
        elif isinstance(node, ast.Name):
            found.append(node.id)
        elif isinstance(node, ast.Attribute):
            found.append(node.attr)
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            found.append(node.name)
        elif isinstance(node, ast.arg):
            found.append(node.arg)
    return found


def test_the_pattern_catches_what_it_should() -> None:
    assert leaks(["db_connection_leak", "Fault injected", "worker paused", "LOCK CONTENTION"]) == [
        "db_connection_leak",
        "Fault injected",
        "worker paused",
        "LOCK CONTENTION",
    ]
    assert leaks(["default_concurrency", "config update: api settings", "rate limit"]) == []


def test_static_agent_visible_text_is_clean(settings: Settings) -> None:
    texts = [
        *(part for change in noise_text.ROUTINE_CHANGES for part in change),
        *(part for change in noise_text.DECOY_CHANGES for part in change),
        *noise_text.HARMLESS_FLAGS,
        *noise_text.FLAG_ACTORS,
        *(f"{method} {path} {body}" for method, path, body in noise_text.WARNING_REQUESTS),
        *(part for fault in FAULTS.values() if fault.own_change for part in fault.own_change),
        *(f"{name} {description}" for name, (_, description) in FEATURE_FLAGS.items()),
        CONFIG_AUTHOR,
        DEMO_DB_APPLICATION_NAME,
        LOCK_APPLICATION_NAME,
        IMPORT_APPLICATION_NAME,
        Settings.model_fields["reporting_db_user"].default,
    ]
    assert leaks(texts) == []


@pytest.mark.parametrize(
    "relative",
    [
        "infra/prometheus/alerts.yml",
        "infra/prometheus/prometheus.yml",
        "infra/alertmanager/alertmanager.yml",
    ],
)
def test_alerting_config_is_clean(relative: str) -> None:
    lines = (ROOT / relative).read_text(encoding="utf-8").splitlines()
    assert leaks([line for line in lines if not line.lstrip().startswith("#")]) == []


def test_demo_app_code_that_can_reach_a_log_is_clean() -> None:
    source = ROOT / "services/demo_app/src/demo_app"
    hits = {
        str(path.relative_to(source)): found
        for path in sorted(source.rglob("*.py"))
        if (found := leaks(_code_text(path)))
    }
    assert hits == {}


def _runtime_text(engine: Engine) -> list[str]:
    with engine.connect() as conn:
        rows = [
            *conn.execute(text("SELECT kind, description, actor FROM change_events")),
            *conn.execute(text("SELECT created_by FROM worker_config_versions")),
            *conn.execute(
                text(
                    "SELECT application_name, usename FROM pg_stat_activity "
                    "WHERE datname = current_database()"
                )
            ),
            *conn.execute(text("SELECT DISTINCT kind FROM transactions")),
        ]
    return [str(value) for row in rows for value in row if value]


@pytest.mark.parametrize("fault_type", list(FaultType))
def test_runtime_text_while_a_fault_is_active_is_clean(
    controller: FaultController, demo_engine: Engine, fault_type: FaultType
) -> None:
    controller.inject(fault_type, InjectRequest(seed=3, own_change_event=True, decoy=True))
    assert leaks(_runtime_text(demo_engine)) == []


def test_noise_text_written_at_runtime_is_clean(targets: Targets, demo_engine: Engine) -> None:
    noise = NoiseGenerator(targets, 1, 2)
    rng = random.Random(5)
    for _ in range(10):
        for action in ACTIONS:
            noise.act(action, rng)
    assert leaks(_runtime_text(demo_engine)) == []


def test_runbooks_never_name_a_fault() -> None:
    """Runbooks may name general causes (decision 17), never a fault code from the catalog."""
    texts = [p.read_text(encoding="utf-8") for p in (ROOT / "docs" / "runbooks").glob("*.md")]
    assert len(texts) == 6
    named = {fault.value for fault in FaultType if any(fault.value in text for text in texts)}
    assert named == set()


def test_agent_prompts_have_no_leak_words() -> None:
    """Agent prompts are agent-visible text: no cause word and no fault name (decision 14). The
    one exception is the root-cause code menu, the same on every incident (decision 68): exactly
    its backticked codes are removed before the check."""
    prompts = sorted((ROOT / "services" / "incidentpilot" / "prompts").rglob("*.md"))
    assert len(prompts) >= 10
    texts = [p.read_text(encoding="utf-8") for p in prompts]
    for code in ROOT_CAUSE_CODES:
        texts = [text.replace(f"`{code}`", "") for text in texts]
    assert leaks(texts) == []
