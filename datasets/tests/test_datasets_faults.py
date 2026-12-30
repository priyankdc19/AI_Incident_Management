import json
import re
from pathlib import Path

from incident_catalog import ROOT_CAUSE_CODES
from incident_datasets.faults import FAULTS, HELD_OUT, Group

from fault_controller.faults import FaultType

ROOT = Path(__file__).resolve().parents[2]


def test_every_fault_has_info() -> None:
    assert set(FAULTS) == set(FaultType)


def test_root_cause_codes_are_distinct_and_documented() -> None:
    codes = [info.root_cause_code for info in FAULTS.values()]
    assert len(codes) == len(set(codes))
    table = (ROOT / "docs" / "DATASETS.md").read_text(encoding="utf-8")
    for fault, info in FAULTS.items():
        assert f"`{info.root_cause_code}` | `{fault}`" in table


def test_expected_alerts_exist_in_alert_rules() -> None:
    rules = (ROOT / "infra" / "prometheus" / "alerts.yml").read_text(encoding="utf-8")
    names = set(re.findall(r"- alert: (\w+)", rules))
    for info in FAULTS.values():
        assert info.alerts <= names


def test_groups_match_spec() -> None:
    assert FAULTS[HELD_OUT].group is Group.LATENCY
    no_action = {fault for fault, info in FAULTS.items() if info.group is Group.NO_ACTION}
    assert no_action == {FaultType.BAD_INPUT_BATCH, FaultType.TRANSIENT_SPIKE}


def test_every_label_code_is_on_the_diagnosis_menu_and_nothing_else_is() -> None:
    assert sorted({info.root_cause_code for info in FAULTS.values()} | {"unknown"}) == sorted(
        ROOT_CAUSE_CODES
    )


def test_every_fault_has_one_approved_severity() -> None:
    table = json.loads((ROOT / "datasets" / "manifests" / "expected_severity.json").read_text())
    assert table["approved_by"] == "owner"
    assert set(table["severity"]) == {fault.value for fault in FaultType}
    assert set(table["severity"].values()) <= {"sev1", "sev2", "sev3", "sev4"}


def test_every_fault_has_approved_discriminating_tools_that_exist() -> None:
    table = json.loads((ROOT / "datasets" / "manifests" / "discriminating_tools.json").read_text())
    assert table["approved_by"] == "owner"
    assert set(table["tools"]) == {fault.value for fault in FaultType}
    read_only = {
        "get_service_metrics",
        "query_promql",
        "get_active_alerts",
        "get_endpoint_breakdown",
        "get_dependency_health",
        "search_logs",
        "get_error_patterns",
        "get_recent_changes",
        "get_service_config",
        "get_db_activity",
    }
    assert all(tools and set(tools) <= read_only for tools in table["tools"].values())
