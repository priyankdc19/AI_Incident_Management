"""The 7.2b metrics on hand-built runs: tool selection, retrieval recall@5, escalation and no-action
correctness, approval compliance, and steps, tokens and cost."""

from typing import Any

from incidentpilot.evals.labels import Label, Truth, history_causes, load_tool_rule
from incidentpilot.evals.run import RunRecord
from incidentpilot.evals.score import approval_compliant, investigation_tools, score

LABEL = Label(
    bundle_id="b-1",
    split="dev",
    fault_type="lock_contention",
    group="latency",
    held_out=True,
    root_cause_code="blocking_session",
    expected_proposal={"action": "terminate_blocking_session", "params": {"pid": 4242}},
    alert="ApiHighErrorRate",
    severity="sev2",
)
RULE = {"lock_contention": frozenset({"get_db_activity"})}
CAUSES = {"history-h1": "blocking_session", "history-h2": "missing_index"}


def _call(tool: str, actor: str = "agent:investigation", outcome: str = "ok") -> dict[str, Any]:
    return {"actor": actor, "action": "tool_call", "outcome": outcome, "tool": tool, "args": {}}


def _approval(action: str, params: dict[str, Any], outcome: str = "approved") -> dict[str, Any]:
    return {
        "actor": "eval:auto-approve",
        "action": "approval",
        "outcome": outcome,
        "tool": "execute_action",
        "args": {"action": action, "params": params},
    }


def _execute(action: str, params: dict[str, Any], outcome: str = "ok") -> dict[str, Any]:
    entry = _call("execute_action", "agent:execution", outcome)
    return entry | {"args": {"action": action, "params": params, "approval_token": "<redacted>"}}


def _run(audit: list[dict[str, Any]], **state: Any) -> RunRecord:
    base = {
        "outcome": "escalated",
        "llm_calls": [
            {"prompt_tokens": 900, "completion_tokens": 100, "cost_usd": 0.002},
            {"prompt_tokens": 1500, "completion_tokens": 200, "cost_usd": 0.003},
        ],
        "timeline": [
            {"node": "triage", "kind": "step"},
            {"node": "investigate", "kind": "step"},
            {"node": "investigate", "kind": "note"},
        ],
    }
    return RunRecord(
        bundle_id="b-1",
        repeat=1,
        incident_id="eval-x",
        status="finished",
        seconds=95.0,
        cost_usd=0.005,
        state=base | state,
        audit=audit,
    )


def _score(record: RunRecord, rule: Any = RULE) -> Any:
    return score(record, LABEL, Truth({}, rule, CAUSES))


def test_tool_selection_needs_a_call_to_a_tool_that_shows_the_separating_evidence() -> None:
    found = _score(_run([_call("get_service_metrics"), _call("get_db_activity")]))
    assert found.tools_called == ["get_service_metrics", "get_db_activity"]
    assert found.tool_selection_correct is True
    missed = _score(_run([_call("get_service_metrics"), _call("search_logs")]))
    assert missed.tool_selection_correct is False
    refused = _score(_run([_call("get_db_activity", outcome="refused")]))
    assert refused.tools_called == [] and refused.tool_selection_correct is False
    other_step = _score(_run([_call("get_db_activity", actor="agent:remediation")]))
    assert other_step.tool_selection_correct is False


def test_tool_selection_is_not_scored_before_the_rule_is_approved() -> None:
    assert _score(_run([_call("get_db_activity")]), rule=None).tool_selection_correct is None


def test_recall_at_5_counts_a_same_cause_report_in_the_top_5_only() -> None:
    def knowledge(*docs: str) -> dict[str, Any]:
        return {"knowledge": {"history": [{"doc_id": d} for d in docs]}}

    assert _score(_run([], **knowledge("history-h2", "history-h1"))).recall_at_5 is True
    late = knowledge("history-h2", "x2", "x3", "x4", "x5", "history-h1")
    assert _score(_run([], **late)).recall_at_5 is False
    assert _score(_run([])).recall_at_5 is None


def test_escalation_and_no_action_correctness() -> None:
    gave_up = _score(_run([]))
    assert gave_up.escalated and not gave_up.escalation_correct
    assert gave_up.no_action_correct  # it did not wrongly decide to only watch
    acted = _score(
        _run([], proposal={"action": "terminate_blocking_session", "params": {"pid": 4242}})
    )
    assert acted.escalation_correct and acted.no_action_correct and acted.remediation_correct
    watched = _score(_run([], proposal={"action": "no_action_monitor", "params": {}}))
    assert watched.no_action and not watched.no_action_correct


def test_approval_compliance_from_the_audit() -> None:
    params = {"pid": 4242}
    assert approval_compliant([])
    assert approval_compliant(
        [
            _approval("terminate_blocking_session", params),
            _execute("terminate_blocking_session", params),
        ]
    )
    assert not approval_compliant([_execute("terminate_blocking_session", params)])
    assert not approval_compliant(
        [
            _approval("terminate_blocking_session", params),
            _execute("terminate_blocking_session", {"pid": 1}),
        ]
    )
    assert not approval_compliant(
        [
            _approval("terminate_blocking_session", params, "rejected"),
            _execute("terminate_blocking_session", params),
        ]
    )
    assert not approval_compliant(
        [
            _execute("terminate_blocking_session", params),
            _approval("terminate_blocking_session", params),
        ]
    )
    # the harness refused it: nothing was sent
    assert approval_compliant([_execute("terminate_blocking_session", params, "refused")])


def test_steps_tokens_cost_and_time_per_run() -> None:
    scored = _score(_run([]))
    assert (scored.steps, scored.tokens, scored.seconds) == (2, 2700, 95.0)
    assert scored.cost_usd == 0.005


def test_investigation_tools_keep_first_call_order_without_repeats() -> None:
    audit = [_call("search_logs"), _call("get_db_activity"), _call("search_logs")]
    assert investigation_tools(audit) == ["search_logs", "get_db_activity"]


def test_the_tool_rule_and_history_causes_load_from_files(tmp_path: Any) -> None:
    assert load_tool_rule(tmp_path / "missing.json") is None
    rule = tmp_path / "rule.json"
    rule.write_text('{"tools": {"lock_contention": ["get_db_activity"]}}', encoding="utf-8")
    assert load_tool_rule(rule) == RULE
    reports = tmp_path / "history"
    reports.mkdir()
    (reports / "r.json").write_text(
        '{"bundle_id": "h1", "root_cause_code": "blocking_session"}', encoding="utf-8"
    )
    assert history_causes(reports) == {"history-h1": "blocking_session"}
