# Phase 4 — MCP servers and Agentic RAG (3 days)

**Goal:** agents get real evidence through MCP and relevant knowledge through Qdrant.
**ADLC concepts:** tool integration, MCP, Agentic RAG, context engineering, tool security.
**Depends on:** Phases 1–3 (running stack, change events, historical reports, action catalog).

## Deliverables
- `services/mcp_servers`: metrics, logs and remediation servers (FastMCP) with typed tools, plus `get_recent_changes`.
- One third-party MCP server reviewed, run read-only and recorded in DECISIONS.md.
- `services/incidentpilot` RAG module on Qdrant with Ollama embeddings.
- Six runbooks in `docs/runbooks/` (two per live fault type).
- Retrieval report with recall@5 on the development split.

## Design notes
- **Explain MCP** to the owner in 2–3 sentences: a standard way for an AI app (client) to discover and call tools exposed by a server.
- **Transport:** decide stdio versus streamable HTTP in the first task and record it. Recommendation: streamable HTTP so servers run as compose services and tests use a real client.
- **Tool rules:** typed Pydantic inputs and outputs, a timeout on every call, structured errors, and a log line per call.
- **`query_promql`:** accepts only allowlisted query templates with validated label values. Anything else is rejected, never forwarded.
- **`execute_action`:** in this phase it refuses without an approval token and has no real effect. The real verification arrives in Phase 6. **IMPORTANT:** it must still refuse by default.
- **Third-party server:** read-only, least privilege, licence and maintenance reviewed (last release, open issues, permissions requested).
- **RAG pipeline:** query rewriting, metadata filter (`service`, `category`, `severity`, `source_type`), search, an "is this enough?" check, optional second retrieval, answer with citations.
- **Qdrant:** one collection, 1024-dimension vectors (Qwen3 embedding), cosine distance, payload includes `doc_id`, `source_type`, `split`.
- **IMPORTANT:** index only historical, runbook and verified-resolution documents from non-test splits. A test checks that no test-split `doc_id` exists in Qdrant.
- **Context engineering:** retrieval returns short snippets with ids, not whole documents.

## Tasks
### 4.1 Prompt — Build three MCP servers
> Read AGENTS.md, docs/MASTER_PROMPT.md, STATUS.md and this file. In `services/mcp_servers` build three
> servers with the official MCP Python SDK (FastMCP), typed inputs/outputs, timeouts and structured errors:
> **metrics** (`get_service_metrics`, `query_promql` limited to an allowlist, `get_active_alerts`),
> **logs** (`search_logs`, `get_error_patterns` over Loki), **remediation** (`list_actions`,
> `execute_action` — refuses without a valid approval token; real check arrives in Phase 6).
> Also expose `get_recent_changes` (deployment/config history from the demo app). Integration tests that
> discover tools and call them through an MCP client against the running stack.

### 4.2 Prompt — Third-party MCP server
> Evaluate 2–3 actively maintained third-party MCP servers (e.g., a Prometheus or GitHub MCP server).
> Review licence, maintenance, permissions requested. Pick one, run it locally (read-only), connect it,
> and record the choice and review in docs/DECISIONS.md.

### 4.3 Prompt — Agentic RAG
> In `services/incidentpilot` build a RAG module on Qdrant with Ollama embeddings: index historical reports
> and runbooks (`docs/runbooks/*.md` — write 6 short runbooks for the 3 fault types) with metadata filters
> (service, category, severity, source_type). Support query rewriting, metadata filtering, iterative retrieval
> ("is this evidence enough?" check), and citations. Test set never indexed. Retrieval tests: recall@5 on
> the development split.

## Tests
- A real MCP client lists every tool and calls each one against the running stack.
- Invalid input (bad PromQL, unknown action, empty query) returns a structured error and no side effect.
- `execute_action` without a token is refused.
- Retrieval: recall@5 on the development split reported; citations point to real documents.
- No test-split document id exists in Qdrant.

## Risks
- **Prompt injection through logs:** log text is data, not instructions. Tools return it inside typed fields and agents treat it as untrusted.
- **Third-party server permissions:** run it read-only and with no secrets.
- **Weak embeddings:** if recall@5 is low, try metadata filters and query rewriting before changing the model.
- **MCP SDK changes:** verify API details in the official docs before coding.

## Success criteria (all must be true to close the phase)
- An MCP client can list and call every tool; invalid inputs fail safely; calls are logged.
- RAG returns cited, relevant documents; recall@5 reported; no test-split documents in Qdrant.

## Checklist
- [ ] Read AGENTS.md, MASTER_PROMPT.md, STATUS.md; confirm Phase 3 is closed
- [ ] 4.0 Transport choice (stdio vs HTTP) recorded in DECISIONS.md
- [ ] 4.1 Metrics MCP server + integration test
- [ ] 4.1b Logs MCP server + integration test
- [ ] 4.1c Remediation MCP server (refuses without approval token) + test
- [ ] 4.1d `get_recent_changes` tool
- [ ] 4.1e PromQL allowlist with negative tests
- [ ] 4.2 Third-party MCP server reviewed, connected read-only, decision recorded
- [ ] 4.3 6 runbooks written; Qdrant collection with metadata
- [ ] 4.3b Query rewriting, filtering, iterative retrieval, citations
- [ ] 4.3c recall@5 on dev split reported; no test docs indexed (test passes)
- [ ] `.\tasks.ps1 check` passes; STATUS.md updated; one-line log entry added
