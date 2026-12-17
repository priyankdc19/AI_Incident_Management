# Phase 4 — MCP servers and Agentic RAG (3 days)

**Goal:** agents get real evidence through MCP and relevant knowledge through Qdrant.
**ADLC concepts:** tool integration, MCP, Agentic RAG, context engineering, tool security.

## 4.1 Prompt — Build three MCP servers
> Read AGENTS.md, docs/MASTER_PROMPT.md, STATUS.md and this file. In `services/mcp_servers` build three
> servers with the official MCP Python SDK (FastMCP), typed inputs/outputs, timeouts and structured errors:
> **metrics** (`get_service_metrics`, `query_promql` limited to an allowlist, `get_active_alerts`),
> **logs** (`search_logs`, `get_error_patterns` over Loki), **remediation** (`list_actions`,
> `execute_action` — refuses without a valid approval token; real check arrives in Phase 6).
> Also expose `get_recent_changes` (deployment/config history from the demo app). Integration tests that
> discover tools and call them through an MCP client against the running stack.

## 4.2 Prompt — Third-party MCP server
> Evaluate 2–3 actively maintained third-party MCP servers (e.g., a Prometheus or GitHub MCP server).
> Review licence, maintenance, permissions requested. Pick one, run it locally (read-only), connect it,
> and record the choice and review in docs/DECISIONS.md.

## 4.3 Prompt — Agentic RAG
> In `services/incidentpilot` build a RAG module on Qdrant with Ollama embeddings: index historical reports
> and runbooks (`docs/runbooks/*.md` — write 6 short runbooks for the 3 fault types) with metadata filters
> (service, category, severity, source_type). Support query rewriting, metadata filtering, iterative retrieval
> ("is this evidence enough?" check), and citations. Test set never indexed. Retrieval tests: recall@5 on
> the development split.

## Success criteria (all must be true to close the phase)
- An MCP client can list and call every tool; invalid inputs fail safely; calls are logged.
- RAG returns cited, relevant documents; recall@5 reported; no test-split documents in Qdrant.

## Checklist
- [ ] 4.1 Metrics MCP server + integration test
- [ ] 4.1b Logs MCP server + integration test
- [ ] 4.1c Remediation MCP server (refuses without approval token) + test
- [ ] 4.1d `get_recent_changes` tool
- [ ] 4.2 Third-party MCP server reviewed, connected read-only, decision recorded
- [ ] 4.3 6 runbooks written; Qdrant collection with metadata
- [ ] 4.3b Query rewriting, filtering, iterative retrieval, citations
- [ ] 4.3c recall@5 on dev split reported; no test docs indexed
- [ ] `.\tasks.ps1 check` passes; STATUS.md updated
