"""Paired remediation comparison (7.2r): the sign test, the reset input, and scoring of answers."""

from typing import Any

import pytest

from incidentpilot.evals import compare as comparing
from incidentpilot.evals import labels as labelling
from incidentpilot.evals.compare import Answer, compare, markdown, remediation_input, sign_test
from incidentpilot.evals.labels import Label, Truth
from incidentpilot.evals.run import RunRecord

ALERT = {
    "name": "ApiHighErrorRate",
    "service": "demo-api",
    "signal": "errors",
    "summary": "errors",
    "starts_at": "2026-12-30T07:00:00Z",
    "fingerprint": "f",
}
DIAGNOSIS = {
    "root_cause": "a flag keeps connections",
    "root_cause_code": "connection_leak",
    "confidence": 0.8,
    "confirmed_facts": [{"statement": "pool full", "evidence_ids": ["ev-1"]}],
    "ruled_out": [{"cause": "slow db", "reason": "fast", "evidence_ids": ["ev-1"]}],
    "enough_evidence": True,
}
FLAG = {"action": "set_feature_flag", "params": {"name": "conn_reuse_v2", "enabled": False}}
RESTART = {"action": "restart_service", "params": {"service": "api"}}


def _record(bundle: str, diagnosis: Any = DIAGNOSIS) -> RunRecord:
    state = {
        "incident_id": f"eval-{bundle}",
        "source": "replay",
        "bundle_id": bundle,
        "alert": ALERT,
        "diagnosis": diagnosis,
        "proposal": FLAG | {"risk": "low", "expected_effect": "pool frees"},
        "approval_status": "approved",
        "outcome": "escalated",
    }
    return RunRecord(
        bundle_id=bundle, repeat=1, incident_id=f"eval-{bundle}", status="finished", state=state
    )


def _label(bundle: str) -> Label:
    return Label(
        bundle_id=bundle,
        split="validation",
        fault_type="db_connection_leak",
        group="latency",
        held_out=False,
        root_cause_code="connection_leak",
        expected_proposal=FLAG,
        alert="ApiHighErrorRate",
        severity="sev2",
    )


def _answer(bundle: str, version: str, proposal: Any) -> Answer:
    full = proposal | {"risk": "low", "expected_effect": "x"} if proposal else None
    return Answer(bundle_id=bundle, repeat=1, version=version, proposal=full, cost_usd=0.002)


def test_sign_test_matches_known_values() -> None:
    assert sign_test(0, 0) == 1.0
    assert sign_test(3, 3) == 1.0
    assert sign_test(0, 5) == pytest.approx(0.0625)  # 2 * (1/2)^5
    assert sign_test(1, 9) == pytest.approx(0.021484375)  # 2 * 11/1024


def test_the_remediation_input_is_the_case_before_its_proposal() -> None:
    state = remediation_input(_record("b-1"))
    assert state is not None
    assert state.proposal is None and state.approval_status is None
    assert state.diagnosis is not None and state.diagnosis.root_cause_code == "connection_leak"
    assert remediation_input(_record("b-2", diagnosis=None)) is None


def test_answers_are_scored_in_pairs_and_the_rule_decides(monkeypatch: pytest.MonkeyPatch) -> None:
    records = [_record(f"b-{i}") for i in range(1, 5)]
    truth = Truth({r.bundle_id: _label(r.bundle_id) for r in records}, None, {})
    monkeypatch.setattr(labelling, "load_truth", lambda: truth)
    answers = [
        _answer("b-1", "v1", FLAG),
        _answer("b-1", "v2", FLAG),
        _answer("b-2", "v1", RESTART),
        _answer("b-2", "v2", FLAG),
        _answer("b-3", "v1", None),
        _answer("b-3", "v2", FLAG),
        _answer("b-4", "v1", RESTART),
        _answer("b-4", "v2", RESTART),
    ]
    result = compare(records, answers, ["v1", "v2"])
    assert result["versions"]["v1"]["remediation"] == 0.25
    assert result["versions"]["v2"]["remediation"] == 0.75
    assert result["versions"]["v1"]["escalation"] == 0.75  # gave up once: an escalation
    assert result["pairs"] == {
        "n": 4,
        "both_right": 1,
        "only_v1": 0,
        "only_v2": 2,
        "both_wrong": 1,
        "p_value": 0.5,
    }
    assert result["verdict"] == "keep v2"
    assert [d["bundle_id"] for d in result["differences"]] == ["b-2", "b-3"]
    text = markdown("validation-x", result, ["v1", "v2"])
    assert "**keep v2**" in text and "| v1 | 4 | 25% |" in text

    worse = [a.model_copy(update={"version": "v2" if a.version == "v1" else "v1"}) for a in answers]
    assert compare(records, worse, ["v1", "v2"])["verdict"] == "return to v1"


def test_the_comparison_does_not_load_labels_before_scoring() -> None:
    assert "load_truth" not in vars(comparing)
