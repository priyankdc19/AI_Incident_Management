"""Runbooks: one per alert, matching metadata, only real tools and actions, no staging words."""

import asyncio
from typing import cast

import pytest
from incident_catalog import ACTIONS
from mcp import Client

from incidentpilot.knowledge.runbooks import (
    ALERTS,
    RUNBOOKS,
    file_name,
    load,
    parse,
    problems,
    render,
)
from mcp_servers.servers import build
from mcp_servers.sources import Source
from mcp_servers.tools.metrics import QUERY_IDS


class _NoSource:
    mode = "replay"


def _allowed() -> set[str]:
    async def tools() -> list[tuple[str, list[str]]]:
        found = []
        for server in build(cast(Source, _NoSource()), 10).values():
            async with Client(server) as client:
                for tool in (await client.list_tools()).tools:
                    found.append((tool.name, list(tool.input_schema.get("properties", {}))))
        return found

    listed = asyncio.run(tools())
    names = {name for name, _ in listed} | {p for _, params in listed for p in params}
    names |= set(ACTIONS) | {p for a in ACTIONS.values() for p in a.params.model_fields}
    return names | set(QUERY_IDS)


def test_every_alert_has_one_runbook_with_matching_metadata() -> None:
    runbooks = {r.alert: r for r in load()}
    assert set(runbooks) == set(ALERTS)
    for alert, runbook in runbooks.items():
        info = ALERTS[alert]
        assert (runbook.service, runbook.category, runbook.severity) == (
            info.service,
            info.category,
            info.severity,
        )
        assert runbook.doc_id == f"runbook-{file_name(alert).removesuffix('.md')}"
        assert 300 <= len(runbook.body.split()) <= 700


def test_runbooks_name_only_real_tools_and_actions_and_no_staging() -> None:
    allowed = _allowed()
    assert {r.alert: problems(r.body, allowed) for r in load()} == {a: [] for a in ALERTS}


def test_every_runbook_offers_escalation_and_monitoring() -> None:
    for runbook in load():
        assert "`escalate_to_human`" in runbook.body
        assert "`no_action_monitor`" in runbook.body


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("Call `get_logs_everything` first.", ["unknown name `get_logs_everything`"]),
        ("Set `fx_cached_rates` to true.", ["unknown name `fx_cached_rates`"]),
        (
            "This alert was injected by the test bench.",
            ["staging word 'injected'", "staging word 'test bench'"],
        ),
        ("Call `get_db_activity` and check blocked `pid` values.", []),
    ],
)
def test_code_checks_catch_unknown_names_and_staging_words(body: str, expected: list[str]) -> None:
    assert problems(body, _allowed()) == expected


def test_render_and_parse_round_trip() -> None:
    path = RUNBOOKS / file_name("ApiHighLatency")
    runbook = parse(path.read_text(encoding="utf-8"))
    assert parse(render(runbook)) == runbook
