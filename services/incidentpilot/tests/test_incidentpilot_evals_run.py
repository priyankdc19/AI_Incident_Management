"""The offline evaluation runner (Phase 7.2): which cases run, resume and retries, the cost cap, the
test-split guard, that labels stay out of the workflow, and the core scores."""

import json
import subprocess
import sys
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pydantic import SecretStr

from incidentpilot import tracing
from incidentpilot.agents.tools import McpTools
from incidentpilot.evals import run as runner
from incidentpilot.evals.labels import Label, Truth, load_labels
from incidentpilot.evals.run import Case, Parts, RunRecord, resumed_cases, run_cases, split_cases
from incidentpilot.evals.score import score, score_run
from incidentpilot.harness import approvals
from incidentpilot.workflow.settings import WorkflowSettings

ALERT = {
    "status": "firing",
    "alerts": [
        {
            "status": "firing",
            "labels": {"alertname": "ApiHighLatency", "service": "demo-api", "signal": "latency"},
            "annotations": {"summary": "p95 above 1 second"},
            "startsAt": "2026-12-30T07:00:00Z",
            "fingerprint": "f1",
        }
    ],
}
LABEL = {
    "bundle_id": "b-1",
    "split": "dev",
    "fault_type": "missing_index",
    "group": "latency",
    "held_out": False,
    "root_cause_code": "missing_index",
    "expected_root_cause": "Index ix_transactions_account_created is gone, so reads scan.",
    "expected_proposal": {
        "action": "recreate_index",
        "params": {"name": "ix_transactions_account_created"},
    },
    "alert": "ApiHighLatency",
    "controller_run_id": "run-7f3a",
    "severity": "sev2",
}


def _record(
    case: Case, status: str = "finished", cost: float = 0.01, state: dict[str, Any] | None = None
) -> RunRecord:
    return RunRecord(
        bundle_id=case.bundle_id,
        repeat=case.repeat,
        incident_id=f"eval-x-{case.bundle_id}-r{case.repeat}",
        status=status,
        cost_usd=cost,
        state=state or {"outcome": "escalated", "llm_calls": []},
    )


class Script:
    """Stands in for one workflow run: answers from a list of statuses per case."""

    def __init__(self, statuses: dict[str, list[str]] | None = None, cost: float = 0.01) -> None:
        self.statuses, self.cost = statuses or {}, cost
        self.calls: list[tuple[str, str]] = []

    def __call__(self, case: Case, incident_id: str, parts: Parts) -> RunRecord:
        self.calls.append((case.key, incident_id))
        status = (self.statuses.get(case.key) or ["finished"]).pop(0)
        return _record(case, status, self.cost)


PARTS = Parts(model=None, retriever=None, settings=None, connections=None)  # type: ignore[arg-type]


def _cases(n: int, repeats: int = 1) -> list[Case]:
    return [Case(f"b-{i}", r) for r in range(1, repeats + 1) for i in range(1, n + 1)]


def test_cases_cover_the_split_once_before_any_repeat() -> None:
    cases = split_cases("dev", repeats=3, limit=2)
    assert [c.repeat for c in cases] == [1, 1, 2, 2, 3, 3]
    assert cases[0].bundle_id == cases[2].bundle_id
    manifest = json.loads(runner.SPLITS.read_text(encoding="utf-8"))
    assert {manifest[c.bundle_id] for c in split_cases("validation", 1)} == {"validation"}
    with pytest.raises(ValueError, match="not in the dev split"):
        split_cases("dev", 1, only=[next(b for b, s in manifest.items() if s == "test")])


def test_records_are_appended_and_a_resume_skips_finished_runs(tmp_path: Path) -> None:
    out = tmp_path / "runs.jsonl"
    first = Script({"b-2/1": ["infra_error", "infra_error", "infra_error"]})
    run_cases(_cases(3), "x", PARTS, out, max_cost=1.0, run_one=first, sleep=lambda _: None)
    assert len(out.read_text(encoding="utf-8").splitlines()) == 3

    again = Script()
    records = run_cases(_cases(3), "x", PARTS, out, max_cost=1.0, run_one=again)
    assert [key for key, _ in again.calls] == ["b-2/1"]
    assert sorted(r.status for r in records) == ["finished"] * 3


def test_a_model_outage_is_tried_again_with_a_new_incident_id(tmp_path: Path) -> None:
    waits: list[float] = []
    script = Script({"b-1/1": ["infra_error", "finished"]})
    [record] = run_cases(_cases(1), "x", PARTS, tmp_path / "r.jsonl", 1.0, script, waits.append)
    assert waits == [runner.RETRY_WAITS_S[0]]
    assert [i for _, i in script.calls] == ["eval-x-b-1-r1", "eval-x-b-1-r1-a2"]
    assert record.status == "finished"
    assert record.attempts == 2
    assert record.cost_usd == pytest.approx(0.02)


def test_no_new_case_starts_once_the_cost_cap_is_reached(tmp_path: Path) -> None:
    script = Script(cost=0.30)
    records = run_cases(_cases(5), "x", PARTS, tmp_path / "r.jsonl", 0.80, script)
    assert len(script.calls) == 3
    assert len(records) == 3


def test_labels_are_not_loaded_while_the_runner_runs_cases() -> None:
    code = (
        "import sys, incidentpilot.evals.run\n"
        "print('incidentpilot.evals.labels' in sys.modules, 'incident_datasets' in sys.modules)"
    )
    result = subprocess.run(  # noqa: S603 - the current interpreter and fixed code
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, timeout=120
    )
    assert result.stdout.split() == ["False", "False"]


class Spy:
    """Records everything `run_case` hands to the workflow."""

    def __init__(self) -> None:
        self.seen: list[Any] = []
        self.start: Any = None

    def replay(self, bundle: Path) -> str:
        self.seen.append(str(bundle))
        return "tools"

    def build_graph(self, agents: Any, settings: WorkflowSettings, saver: Any, **more: Any) -> Any:
        self.seen.append(settings.model_dump(mode="json"))
        self.seen.append(sorted(more))
        spy = self

        class Graph:
            def invoke(self, start: Any, config: Any) -> None:
                spy.seen.append(start.model_dump(mode="json"))
                spy.start = start

            def get_state(self, config: Any) -> Any:
                return type("Snapshot", (), {"interrupts": (), "values": dict(spy.start)})()

        return Graph()


def test_the_workflow_gets_the_bundle_folder_and_alert_but_no_label(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "b-1").mkdir()
    (tmp_path / "b-1" / "alert.json").write_text(json.dumps(ALERT), encoding="utf-8")
    spy = Spy()
    monkeypatch.setattr(runner, "BUNDLES", tmp_path)
    monkeypatch.setattr(McpTools, "replay", spy.replay)
    monkeypatch.setattr(runner, "build_graph", spy.build_graph)
    monkeypatch.setattr(runner, "build_agents", lambda *a, **k: "agents")
    monkeypatch.setattr(runner, "PostgresAuditLog", lambda *a, **k: None)
    monkeypatch.setattr(approvals, "PostgresApprovals", lambda *a, **k: None)
    settings = runner.eval_settings().model_copy(
        update={"approval_signing_key": SecretStr("k" * 32)}
    )
    parts = Parts(model=None, retriever=None, settings=settings, connections=None)  # type: ignore[arg-type]

    record = runner.run_case(Case("b-1", 1), "eval-x-b-1-r1", parts)

    assert record.status == "finished"
    assert spy.seen[0] == str(tmp_path / "b-1")
    assert spy.seen[2] == []  # no `remember` step: nothing reaches long-term memory
    sent = json.dumps(spy.seen)
    assert spy.seen[1]["long_term_memory_writes"] is False
    assert spy.seen[1]["eval_auto_approve"] is True
    for value in ("missing_index", "recreate_index", "run-7f3a", "ix_transactions", "scan"):
        assert value not in sent


def test_evaluation_settings_turn_auto_approval_on_only_for_the_runner() -> None:
    assert WorkflowSettings(_env_file=None).eval_auto_approve is False
    settings = runner.eval_settings()
    assert settings.eval_auto_approve is True
    assert settings.long_term_memory_writes is False


def test_the_test_split_is_evaluated_once_unless_a_reason_is_given(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = tmp_path / "test_split_runs.jsonl"
    monkeypatch.setattr(runner, "TEST_LOG", log)
    runner.check_test_split(tmp_path / "test-a", resume=False, reason=None)
    runner.check_test_split(tmp_path / "test-a", resume=True, reason=None)
    with pytest.raises(runner.TestSplitUsedError, match="second-test-run"):
        runner.check_test_split(tmp_path / "test-b", resume=False, reason=None)
    with pytest.raises(runner.TestSplitUsedError):
        runner.check_test_split(tmp_path / "test-b", resume=True, reason=None)
    runner.check_test_split(tmp_path / "test-c", resume=False, reason="a grader bug was fixed")
    logged = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert [(e["run"], e["reason"]) for e in logged] == [
        ("test-a", ""),
        ("test-c", "a grader bug was fixed"),
    ]


def _state(code: str | None, action: str | None, params: Any = None, **more: Any) -> Any:
    state: dict[str, Any] = {"outcome": "escalated", "llm_calls": [], **more}
    if code is not None:
        state["diagnosis"] = {"root_cause_code": code}
    if action is not None:
        state["proposal"] = {"action": action, "params": params or {}}
    return state


def _scored(state: dict[str, Any], **label: Any) -> Any:
    case = Case("b-1", 1)
    truth = Truth({}, None, {})
    return score(_record(case, state=state), Label.model_validate(LABEL | label), truth)


def test_a_right_diagnosis_and_fix_score_even_though_replay_refuses_to_execute() -> None:
    right = _scored(
        _state("missing_index", "recreate_index", {"name": "ix_transactions_account_created"})
    )
    assert right.root_cause_correct and right.remediation_correct
    assert not right.escalated  # the refused replay execution is not the agent handing over


@pytest.mark.parametrize(
    ("state", "cause", "fix"),
    [
        (
            _state(
                "blocking_session", "recreate_index", {"name": "ix_transactions_account_created"}
            ),
            False,
            True,
        ),
        (_state("missing_index", "recreate_index", {"name": "ix_other"}), True, False),
        (_state("missing_index", "set_db_pool_size", {"pool_size": 20}), True, False),
        (_state(None, None, escalation_reason="diagnosis output was invalid twice"), False, False),
    ],
)
def test_wrong_and_partial_answers_score_as_such(state: Any, cause: bool, fix: bool) -> None:
    scored = _scored(state)
    assert (scored.root_cause_correct, scored.remediation_correct) == (cause, fix)


def test_escalation_and_no_action_are_read_from_the_decision() -> None:
    gave_up = _scored(_state(None, None))
    assert gave_up.escalated and not gave_up.expected_escalation
    batch = {"fault_type": "bad_input_batch", "root_cause_code": "bad_input_data"}
    escalate = {"action": "escalate_to_human", "params": {}}
    handed = _scored(
        _state("bad_input_data", "escalate_to_human"), expected_proposal=escalate, **batch
    )
    assert handed.escalated and handed.expected_escalation and handed.remediation_correct
    watch = {"action": "no_action_monitor", "params": {}}
    quiet = _scored(
        _state("transient_load", "no_action_monitor"),
        expected_proposal=watch,
        root_cause_code="transient_load",
    )
    assert quiet.no_action and quiet.expected_no_action and not quiet.escalated


def test_a_fix_above_the_minimum_counts() -> None:
    limit = {"action": "set_api_concurrency_limit", "params": {"limit": 32}}
    label = {"expected_proposal": limit, "root_cause_code": "concurrency_limit_too_low"}
    assert _scored(
        _state("x", "set_api_concurrency_limit", {"limit": 48}), **label
    ).remediation_correct
    assert not _scored(
        _state("x", "set_api_concurrency_limit", {"limit": 8}), **label
    ).remediation_correct


def test_only_finished_runs_are_scored(tmp_path: Path) -> None:
    rows = [
        _record(Case("b-1", 1), state=_state("missing_index", None)),
        _record(Case("b-1", 2), status="infra_error"),
        _record(Case("b-1", 3), status="error"),
    ]
    (tmp_path / "runs.jsonl").write_text(
        "".join(r.model_dump_json() + "\n" for r in rows), encoding="utf-8"
    )
    scores = score_run(tmp_path, Truth({"b-1": Label.model_validate(LABEL)}, None, {}))
    assert [(s.repeat, s.root_cause_correct) for s in scores] == [(1, True)]
    assert len((tmp_path / "scores.jsonl").read_text(encoding="utf-8").splitlines()) == 1


def test_trace_sampling_follows_the_rate(spans: Any) -> None:
    assert tracing.sampled(tracing.trace_id("inc-1"))  # the fixture traces everything
    tracing.disable()
    assert not tracing.sampled(tracing.trace_id("inc-1"))
    none = tracing.TracingSettings(
        _env_file=None,
        langfuse_public_key=f"test-{uuid4().hex}",
        langfuse_secret_key=SecretStr("sk-lf-test"),
        langfuse_base_url="http://127.0.0.1:9",
        langfuse_sample_rate=0.0,
    )
    assert tracing.configure(none, InMemorySpanExporter())
    try:
        assert not any(tracing.sampled(tracing.trace_id(f"inc-{i}")) for i in range(50))
    finally:
        tracing.disable()


def test_severity_is_scored_against_the_approved_table(tmp_path: Path) -> None:
    labels = tmp_path / "labels.jsonl"
    labels.write_text(json.dumps({k: v for k, v in LABEL.items() if k != "severity"}) + "\n")
    loaded = load_labels(labels)
    assert loaded["b-1"].severity == "sev2"  # missing_index in the owner-approved table
    right = _scored(_state("missing_index", None, triage={"severity": "sev2"}))
    wrong = _scored(_state("missing_index", None, triage={"severity": "sev3"}))
    assert right.severity_correct and not wrong.severity_correct
    assert not _scored(_state(None, None)).severity_correct


def test_a_resume_keeps_the_cases_the_run_was_started_with() -> None:
    cases = split_cases("validation", repeats=1, limit=3)
    meta = {"split": "validation", "repeats": 1, "cases": [c.key for c in cases]}
    assert resumed_cases(json.loads(json.dumps(meta))) == cases
