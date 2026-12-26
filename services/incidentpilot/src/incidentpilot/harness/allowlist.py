"""Which MCP tools each workflow step may call (SPEC 5.2). Anything not listed is refused, so a
tool added to a server later is unavailable until someone allows it here. Only the execution step
(Phase 6.2) may call `execute_action`. The third-party Prometheus server is given to no step."""

from typing import Literal

Step = Literal[
    "triage", "investigation", "knowledge", "diagnosis", "remediation", "execution", "verification"
]

SERVERS = ("metrics", "logs", "platform", "remediation")
READ_TOOLS = frozenset(
    {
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
)
# Tools that change the system: the audit log gets a "requested" row before each call.
CHANGES = frozenset({"execute_action"})
ALLOWED: dict[Step, frozenset[str]] = {
    "triage": frozenset(),
    "investigation": READ_TOOLS,
    "knowledge": frozenset(),
    "diagnosis": frozenset(),
    "remediation": frozenset({"list_actions"}),
    "execution": frozenset({"execute_action"}),
    "verification": READ_TOOLS,
}
