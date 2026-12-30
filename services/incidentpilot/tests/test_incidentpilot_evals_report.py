"""The evaluation report: JSON and Markdown files with every metric, and scores sent to Langfuse
only for runs that were traced."""

import json
from pathlib import Path
from typing import Any

import pytest

from incidentpilot import tracing
from incidentpilot.evals import report as reporting
from incidentpilot.evals.labels import Label, Truth
from incidentpilot.evals.run import RunRecord

LABEL = Label(
    bundle_id="b-1",
    split="test",
    fault_type="worker_paused",
    group="easy",
    held_out=False,
    root_cause_code="worker_stopped",
    expected_proposal={"action": "set_worker_concurrency", "params": {"concurrency": 2}},
    alert="JobBacklogGrowing",
    severity="sev3",
)
META: dict[str, Any] = {
    "run": "test-20261230T000000-abcd",
    "split": "test",
    "commit": "abc1234",
    "model": "openai/gpt-6-luna",
    "temperature": "provider default (not set)",
    "prompts": {"triage": "v1", "diagnosis": "v2"},
    "repeats": 2,
    "cases": ["b-1/1", "b-1/2"],
    "trace_rate": 0.1,
}


def _record(repeat: int, status: str, trace: str | None = None) -> RunRecord:
    state = {
        "outcome": "escalated",
        "triage": {"severity": "sev3"},
        "diagnosis": {"root_cause_code": "worker_stopped"},
        "proposal": {"action": "set_worker_concurrency", "params": {"concurrency": 2}},
        "llm_calls": [{"prompt_tokens": 1000, "completion_tokens": 100, "cost_usd": 0.01}],
        "timeline": [{"node": "triage", "kind": "step"}],
    }
    return RunRecord(
        bundle_id="b-1",
        repeat=repeat,
        incident_id=f"eval-{repeat}",
        status=status,
        seconds=120.0,
        cost_usd=0.01,
        trace_id=trace,
        state=state,
    )


@pytest.fixture
def run_dir(tmp_path: Path) -> Path:
    folder: Path = tmp_path / META["run"]
    folder.mkdir()
    (folder / "meta.json").write_text(json.dumps(META), encoding="utf-8")
    rows = [_record(1, "finished", "a" * 32), _record(2, "infra_error")]
    (folder / "runs.jsonl").write_text(
        "".join(r.model_dump_json() + "\n" for r in rows), encoding="utf-8"
    )
    return folder


def test_the_report_files_hold_every_metric(
    run_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tracing, "score", lambda *a, **k: None)
    truth = Truth({"b-1": LABEL}, None, {})
    report = reporting.write_report(run_dir, truth, tmp_path / "reports")

    saved = json.loads((tmp_path / "reports" / f"{META['run']}.json").read_text(encoding="utf-8"))
    assert saved == report
    assert set(saved["metrics"]) == {field for field, _ in reporting.RATES}
    assert saved["runs"] == {"finished": 1, "infra_error": 1, "error": 0}
    assert saved["metrics"]["root_cause_correct"] == {"rate": 1.0, "n": 1}
    assert saved["metrics"]["tool_selection_correct"] == {"rate": None, "n": 0}
    assert saved["mean_per_run"] == {"steps": 1, "seconds": 120.0, "tokens": 1100, "cost_usd": 0.01}

    text = (tmp_path / "reports" / f"{META['run']}.md").read_text(encoding="utf-8")
    for _, title in reporting.RATES:
        assert title in text
    for row in ("Steps", "Seconds", "Tokens", "Cost (USD)"):
        assert f"| {row} |" in text
    assert "on our benchmark" in text  # the test split says so
    assert "1 runs stopped by a model outage" in text
    assert "tool rule is not approved yet" in text


def test_scores_go_only_to_traced_runs_with_fixed_ids(
    run_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[tuple[Any, ...]] = []
    monkeypatch.setattr(tracing, "score", lambda *args: sent.append(args))
    reporting.write_report(run_dir, Truth({"b-1": LABEL}, None, {}), tmp_path / "reports")
    assert {trace for trace, *_ in sent} == {"a" * 32}
    names = [name for _, name, *_ in sent]
    assert "tool_selection_correct" not in names  # not scored, so not sent
    assert {"root_cause_correct", "severity_correct", "cost_usd", "steps"} <= set(names)


def test_a_langfuse_score_replaces_the_earlier_one(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, Any]] = []

    class Client:
        def create_score(self, **fields: Any) -> None:
            calls.append(fields)

    monkeypatch.setattr(tracing, "_client", Client())
    tracing.score("t1", "root_cause_correct", True)
    tracing.score("t1", "root_cause_correct", False)
    tracing.score("t1", "cost_usd", 0.01)
    assert calls[0]["score_id"] == calls[1]["score_id"] == "t1-root_cause_correct"
    assert [c["data_type"] for c in calls] == ["BOOLEAN", "BOOLEAN", "NUMERIC"]
