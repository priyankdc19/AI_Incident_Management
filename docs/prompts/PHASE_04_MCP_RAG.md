# Phase 4 — MCP servers and Agentic RAG (3 days)

**Goal:** agents get real evidence through MCP and relevant knowledge through Qdrant.
**ADLC concepts:** tool integration, MCP, Agentic RAG, context engineering, tool security.
**Depends on:** Phases 1–3 (running stack, change events, replay bundles, history reports, action catalog).

## Deliverables
- `services/mcp_servers`: metrics, logs, platform (read-only) and remediation servers (FastMCP) with typed tools (decision 15).
- A data-source interface with live and replay implementations behind every read tool.
- One third-party MCP server reviewed, run read-only and recorded in DECISIONS.md.
- `services/incidentpilot` RAG module on Qdrant with Ollama embeddings.
- Six runbooks in `docs/runbooks/`, one per alert (symptom), written as diagnostic decision trees.
- Retrieval report with recall@5 on the development split.

## Design notes
- **Explain MCP** to the owner in 2–3 sentences: a standard way for an AI app (client) to discover and call tools exposed by a server.
- **Transport:** decide stdio versus streamable HTTP in the first task and record it. Recommendation: streamable HTTP so servers run as compose services and tests use a real client.
- **Tool rules:** typed Pydantic inputs and outputs, a timeout on every call, structured errors, and a log line per call.
- **Tool catalog:** `docs/SPEC.md` 5.3. The discriminating tools are `get_endpoint_breakdown`, `get_dependency_health`
  (metrics), `get_service_config` and `get_db_activity` (platform). Without them the latency faults cannot be told apart.
- **Live and replay sources:** tool logic computes its output from a source interface. Live reads Prometheus, logs,
  Postgres and the demo admin API (read endpoints only); replay reads a Phase 3 bundle. A test runs each tool on live
  data captured into a bundle and checks that replay returns the same output. **IMPORTANT:** replay mode is named
  and logged as `replay` and never presented as live.
- **Remediation server:** `execute_action` calls the demo admin API, or `/ops/restart` for `restart_service`
  (decision 18). It never touches Docker. Keys come from env and are held only by this server.
- **RAM:** the four servers may run as one container (one process mounting each server at its own path).
- **`query_promql`:** accepts only allowlisted query templates with validated label values. Anything else is rejected, never forwarded.
- **`execute_action`:** in this phase it refuses without an approval token and has no real effect. The real verification arrives in Phase 6. **IMPORTANT:** it must still refuse by default.
- **Third-party server:** read-only, least privilege, licence and maintenance reviewed (last release, open issues, permissions requested).
- **Runbooks:** one per alert, as decision trees ("check X with tool Y; if Z, consider ..."). Drafted with the
  generator model (decision 17), reviewed by a second model for answer leaks (for example "this alert always means
  the pool"), checked by a script that every named tool exists, and read by the owner for clarity. They may mention
  general causes, including lock contention, as any SRE document would.
- **RAG pipeline:** query rewriting, metadata filter (`service`, `category`, `severity`, `source_type`), search, an "is this enough?" check, optional second retrieval, answer with citations.
- **Qdrant:** one collection, 1024-dimension vectors (Qwen3 embedding), cosine distance, payload includes `doc_id`, `source_type`, `split`.
- **IMPORTANT:** index only runbooks, history-split reports and verified resolutions. A test checks that no dev,
  validation or test run id exists in Qdrant.
- **Context engineering:** retrieval returns short snippets with ids, not whole documents.

## Tasks
### 4.1 Prompt — Build four MCP servers
> Read AGENTS.md, docs/MASTER_PROMPT.md, STATUS.md and this file. In `services/mcp_servers` build four
> servers with the official MCP Python SDK (FastMCP), typed inputs/outputs, timeouts and structured errors, with the
> tools in `docs/SPEC.md` 5.3: **metrics**, **logs**, **platform** (read-only) and **remediation** (`execute_action`
> refuses without a valid approval token; real check arrives in Phase 6). Every read tool goes through the live/replay
> source interface. Integration tests that discover tools and call them through an MCP client against the running
> stack, plus the live-versus-replay equality test. Free text from the system (log messages, change
> descriptions, config strings, DB query text) is returned only inside typed fields marked as untrusted data,
> never merged into tool descriptions or error messages (decision 35).

### 4.2 Prompt — Third-party MCP server
> Evaluate 2–3 actively maintained third-party MCP servers (e.g., a Prometheus or GitHub MCP server).
> Review licence, maintenance, permissions requested. Pick one, run it locally (read-only), connect it,
> and record the choice and review in docs/DECISIONS.md.

### 4.3 Prompt — Agentic RAG
> In `services/incidentpilot` build a RAG module on Qdrant with Ollama embeddings: index historical reports
> and runbooks (`docs/runbooks/*.md` — 6 runbooks, one per alert, under the rules above) with metadata filters
> (service, category, severity, source_type). Support query rewriting, metadata filtering, iterative retrieval
> ("is this evidence enough?" check), and citations. Only history-split reports indexed. Retrieval tests: recall@5 on
> the development split.

## Tests
- A real MCP client lists every tool and calls each one against the running stack.
- Invalid input (bad PromQL, unknown action, empty query) returns a structured error and no side effect.
- `execute_action` without a token is refused.
- Retrieval: recall@5 on the development split reported; citations point to real documents.
- No dev, validation or test run id exists in Qdrant.
- A log line and a change event containing planted instruction text come back unchanged, inside their typed field.
- Replay output equals live output for every read tool on the same captured data.
- The remediation server has no Docker access and refuses actions outside the catalog.

## Risks
- **Prompt injection through logs, changes, config or runbooks:** that text is data, not instructions. Tools return
  it inside typed untrusted fields (here), prompts fence it (Phase 5), the harness flags it (Phase 6), and Phase 7
  measures whether agents follow it (decision 35).
- **Third-party server permissions:** run it read-only and with no secrets.
- **Runbooks that give the answer away:** the leak review and the Phase 7 "agent without RAG" ablation expose it.
- **Weak embeddings:** if recall@5 is low, try metadata filters and query rewriting before changing the model.
- **MCP SDK changes:** verify API details in the official docs before coding.

## Success criteria (all must be true to close the phase)
- An MCP client can list and call every tool; invalid inputs fail safely; calls are logged.
- Replay and live tool outputs match.
- RAG returns cited, relevant documents; recall@5 reported; only history-split reports in Qdrant.

## Checklist
- [x] Read AGENTS.md, MASTER_PROMPT.md, STATUS.md; confirm Phase 3 is closed
- [x] 4.0 Transport choice (stdio vs HTTP) recorded in DECISIONS.md
- [x] 4.1 Metrics MCP server + integration test
- [x] 4.1b Logs MCP server + integration test
- [x] 4.1c Platform MCP server (`get_recent_changes`, `get_service_config`, `get_db_activity`) + test
- [x] 4.1d Remediation MCP server (refuses without approval token; admin API and `/ops/restart` only) + test
- [x] 4.1f Live/replay source interface; replay equals live (test passes)
- [x] 4.1g `get_endpoint_breakdown` and `get_dependency_health` in the metrics server
- [x] 4.1e PromQL allowlist with negative tests
- [x] 4.1h Free text returned only in typed untrusted fields; planted-instruction test passes
- [x] 4.2 Third-party MCP server reviewed, connected read-only, decision recorded
- [ ] 4.3 6 symptom runbooks drafted, leak-reviewed, tool-checked, owner-read; Qdrant collection with metadata
- [ ] 4.3b Query rewriting, filtering, iterative retrieval, citations
- [ ] 4.3c recall@5 on dev split reported; only history reports indexed (test passes)
- [ ] `.\tasks.ps1 check` passes; STATUS.md updated; one-line log entry added
