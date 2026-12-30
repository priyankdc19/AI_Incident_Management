"""Offline evaluation runner (Phase 7, docs/SPEC.md 8).

    uv run python -m incidentpilot.evals.run --split dev|validation|test [--repeats 3]
        [--limit N] [--bundle ID ...] [--max-cost 0.80] [--trace-rate 0.1] [--resume RUN_DIR]
        [--second-test-run REASON]

A resume takes its cases from the run's meta.json, so it keeps the run's size.

Each case is one recorded bundle, run `--repeats` times through the full workflow. The workflow
sees the bundle only through the MCP servers in `replay` mode and starts from the alert, as a live
incident does. The proposal is approved by the evaluation-only auto-approval (audited as
`eval:auto-approve`), and the replay server refuses to execute anything. Long-term memory is never
written: the graph has no `remember` step and the setting is off.

Labels are read only after every workflow run has finished, by `incidentpilot.evals.report`
(which scores the run, writes its reports and puts the scores in Langfuse). While
the cases run, no label is in this process.

A model outage (the network or OpenRouter) is not an agent result: the case is tried again, and if
it still fails it is kept as `infra_error`, which `--resume` runs again. When the model's daily
budget is used up, the run stops and can be resumed the next day. `--max-cost` stops starting new
cases once the run has spent that much.

The test split is evaluated once (AGENTS.md): every test run is logged in
`evals/test_split_runs.jsonl`, and a second one is refused unless `--second-test-run` gives a
reason. Resuming the logged run is not a second run.
"""

import argparse
import json
import logging
import subprocess
import time
import traceback
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from langchain_core.language_models import BaseChatModel
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from psycopg import Connection
from psycopg.rows import DictRow
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, Field

from incidentpilot import tracing
from incidentpilot.agents import (
    diagnosis,
    investigation,
    knowledge,
    remediation,
    triage,
    verification,
)
from incidentpilot.agents.build import build_agents
from incidentpilot.agents.structured import model_name
from incidentpilot.agents.tools import McpTools
from incidentpilot.harness import approvals
from incidentpilot.harness.audit import AuditEntry, MemoryAuditLog, PostgresAuditLog
from incidentpilot.harness.pause import model_stop
from incidentpilot.knowledge.retrieve import Retriever
from incidentpilot.knowledge.settings import ROOT, KnowledgeSettings
from incidentpilot.knowledge.store import QdrantStore
from incidentpilot.llm import LLMClient, LLMSettings, chat_model
from incidentpilot.workflow.checkpoint import SERIALIZER, pool
from incidentpilot.workflow.graph import build_graph
from incidentpilot.workflow.settings import WorkflowSettings
from incidentpilot.workflow.state import Alert, IncidentState

logger = logging.getLogger(__name__)

Split = Literal["dev", "validation", "test"]
Status = Literal["finished", "infra_error", "error"]

BUNDLES = ROOT / "datasets" / "output" / "bundles"
SPLITS = ROOT / "datasets" / "manifests" / "splits.json"
RUNS = ROOT / "evals" / "runs"
TEST_LOG = ROOT / "evals" / "test_split_runs.jsonl"
# waits before trying a case again after a model outage
RETRY_WAITS_S = (30.0, 120.0)


class BudgetUsedError(Exception):
    """The model's daily budget is used up: stop the run; resume it after the reset."""


class TestSplitUsedError(Exception):
    """The test split was evaluated before."""


@dataclass(frozen=True)
class Case:
    bundle_id: str
    repeat: int

    @property
    def key(self) -> str:
        return f"{self.bundle_id}/{self.repeat}"


class RunRecord(BaseModel):
    """One workflow run of one case, as the workflow left it. No label and no score."""

    bundle_id: str
    repeat: int
    incident_id: str
    status: Status
    error: str | None = None
    attempts: int = 1
    seconds: float = 0.0
    cost_usd: float = 0.0
    trace_id: str | None = None
    # the final state; on an error, the state after the last finished step
    state: dict[str, Any] | None = None
    audit: list[dict[str, Any]] = Field(default_factory=list)


def split_cases(split: Split, repeats: int, only: Iterable[str] = (), limit: int = 0) -> list[Case]:
    """The split's bundles in a fixed order, each `repeats` times (repeat 1 of every bundle first,
    so a run cut short by its budget still covers the split)."""
    manifest: dict[str, str] = json.loads(SPLITS.read_text(encoding="utf-8"))
    bundles = sorted(b for b, s in manifest.items() if s == split)
    wanted = set(only)
    if wanted:
        unknown = wanted - set(bundles)
        if unknown:
            raise ValueError(f"not in the {split} split: {sorted(unknown)}")
        bundles = [b for b in bundles if b in wanted]
    if limit:
        bundles = bundles[:limit]
    return [Case(b, r) for r in range(1, repeats + 1) for b in bundles]


def resumed_cases(meta: dict[str, Any]) -> list[Case]:
    """The cases a run was started with, as its meta.json lists them (repeats, limit and bundles
    included), so a resume cannot change the run's size."""
    cases = []
    for key in meta["cases"]:
        bundle, repeat = key.rsplit("/", 1)
        cases.append(Case(bundle, int(repeat)))
    return cases


class _BothAudits:
    """The real audit log, plus a copy of this run's entries for the run record."""

    def __init__(self, stored: PostgresAuditLog) -> None:
        self.stored, self.copy = stored, MemoryAuditLog()

    def record(self, entry: AuditEntry) -> None:
        self.stored.record(entry)
        self.copy.record(entry)


@dataclass
class Parts:
    """What every case shares: the model, knowledge search, settings and the database."""

    model: BaseChatModel
    retriever: Retriever
    settings: WorkflowSettings
    connections: ConnectionPool[Connection[DictRow]]


def _cost(state: dict[str, Any] | None) -> float:
    return sum(call["cost_usd"] for call in (state or {}).get("llm_calls", []))


def run_case(case: Case, incident_id: str, parts: Parts) -> RunRecord:
    """One workflow run on one bundle. Only the bundle's folder reaches the workflow, through the
    replay MCP servers; the alert is the bundle's own `alert.json`."""
    bundle = BUNDLES / case.bundle_id
    alert = Alert.from_webhook(json.loads((bundle / "alert.json").read_text(encoding="utf-8")))
    start = IncidentState(
        incident_id=incident_id, source="replay", bundle_id=case.bundle_id, alert=alert
    )
    audit = _BothAudits(
        PostgresAuditLog(parts.connections, incident_id, "replay", parts.settings.audit_schema)
    )
    stored = approvals.PostgresApprovals(parts.connections)
    tools = McpTools.replay(bundle)
    agents = build_agents(parts.model, tools, parts.retriever, parts.settings, audit, stored)
    graph = build_graph(agents, parts.settings, InMemorySaver(serde=SERIALIZER))
    config: RunnableConfig = {"configurable": {"thread_id": incident_id}}
    began = time.monotonic()
    status: Status = "finished"
    error = None
    with tracing.incident(incident_id, "replay") as trace:
        try:
            graph.invoke(start, config)
        except Exception as failure:
            stop = model_stop(failure)
            if stop is not None and stop.kind == "model_budget":
                raise BudgetUsedError(stop.reason) from failure
            status = "infra_error" if stop is not None else "error"
            error = stop.reason if stop is not None else traceback.format_exc(limit=8)
    snapshot = graph.get_state(config)
    if status == "finished" and snapshot.interrupts:
        status, error = "error", "the run stopped at the approval step"
    state = IncidentState.model_validate(snapshot.values).model_dump(mode="json")
    return RunRecord(
        bundle_id=case.bundle_id,
        repeat=case.repeat,
        incident_id=incident_id,
        status=status,
        error=error,
        seconds=round(time.monotonic() - began, 1),
        cost_usd=_cost(state),
        trace_id=trace if trace is not None and tracing.sampled(trace) else None,
        state=state,
        audit=[_entry(e) for e in audit.copy.entries],
    )


def _entry(entry: AuditEntry) -> dict[str, Any]:
    return {
        "actor": entry.actor,
        "action": entry.action,
        "outcome": entry.outcome,
        "tool": entry.tool,
        "args": entry.args,
        "attempts": entry.attempts,
    }


RunOne = Callable[[Case, str, Parts], RunRecord]


def run_cases(
    cases: list[Case],
    run_id: str,
    parts: Parts,
    out: Path,
    max_cost: float,
    run_one: RunOne = run_case,
    sleep: Callable[[float], None] = time.sleep,
) -> list[RunRecord]:
    """Run every case not yet finished in `out` (runs.jsonl), appending each record as it ends.
    Returns every record of the run, earlier ones included. No label is read here."""
    records = _read(out)
    done = {f"{r.bundle_id}/{r.repeat}" for r in records if r.status != "infra_error"}
    spent = sum(r.cost_usd for r in records)
    for case in cases:
        if case.key in done:
            continue
        if spent >= max_cost:
            logger.info("stopping: %.3f USD spent of %.2f; --resume to go on", spent, max_cost)
            break
        record = _with_retries(case, run_id, parts, run_one, sleep)
        records = [r for r in records if f"{r.bundle_id}/{r.repeat}" != case.key] + [record]
        with out.open("a", encoding="utf-8") as file:
            file.write(record.model_dump_json() + "\n")
        spent += record.cost_usd
        state = record.state or {}
        logger.info(
            "%s r%d: %s, outcome %s, %.0f s, %.4f USD (run total %.3f)",
            case.bundle_id[:8],
            case.repeat,
            record.status,
            state.get("outcome"),
            record.seconds,
            record.cost_usd,
            spent,
        )
    return records


def _with_retries(
    case: Case, run_id: str, parts: Parts, run_one: RunOne, sleep: Callable[[float], None]
) -> RunRecord:
    base = f"eval-{run_id}-{case.bundle_id[:8]}-r{case.repeat}"
    record = run_one(case, base, parts)
    attempts, cost = 1, record.cost_usd
    for wait in RETRY_WAITS_S:
        if record.status != "infra_error":
            break
        logger.info("%s: %s; trying again in %.0f s", base, record.error, wait)
        sleep(wait)
        attempts += 1
        # a new incident id: the earlier attempt's approval and audit rows stay as they were
        record = run_one(case, f"{base}-a{attempts}", parts)
        cost += record.cost_usd
    return record.model_copy(update={"attempts": attempts, "cost_usd": cost})


def _read(out: Path) -> list[RunRecord]:
    if not out.exists():
        return []
    lines = out.read_text(encoding="utf-8").splitlines()
    latest = {}
    for line in lines:
        record = RunRecord.model_validate_json(line)
        latest[f"{record.bundle_id}/{record.repeat}"] = record
    return list(latest.values())


def check_test_split(run_dir: Path, resume: bool, reason: str | None) -> None:
    """Refuse a second evaluation of the test split unless a reason is given; log each one."""
    lines = TEST_LOG.read_text(encoding="utf-8").splitlines() if TEST_LOG.exists() else []
    earlier = [json.loads(line) for line in lines if line.strip()]
    if resume and any(e["run"] == run_dir.name for e in earlier):
        return
    if earlier and not reason:
        first = earlier[0]
        raise TestSplitUsedError(
            f"the test split was evaluated on {first['started']} (run {first['run']}); "
            "a second run needs --second-test-run REASON"
        )
    entry = {"run": run_dir.name, "started": _now(), "commit": _commit(), "reason": reason or ""}
    TEST_LOG.parent.mkdir(parents=True, exist_ok=True)
    with TEST_LOG.open("a", encoding="utf-8") as file:
        file.write(json.dumps(entry) + "\n")


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _commit() -> str:
    result = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
        cwd=ROOT,
    )
    return result.stdout.strip() or "unknown"


def prompt_versions() -> dict[str, str]:
    return {
        "triage": triage.VERSION,
        "investigation": investigation.VERSION,
        "knowledge": knowledge.VERSION,
        "diagnosis": diagnosis.VERSION,
        "remediation": remediation.VERSION,
        "verification": verification.VERSION,
    }


def eval_settings() -> WorkflowSettings:
    """The workflow settings for evaluation: auto-approval on (replay only), memory writes off."""
    return WorkflowSettings().model_copy(
        update={"eval_auto_approve": True, "long_term_memory_writes": False}
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", required=True, choices=["dev", "validation", "test"])
    parser.add_argument("--repeats", type=int, help="runs per bundle (default 3)")
    parser.add_argument("--limit", type=int, default=0, help="only the first N bundles")
    parser.add_argument("--bundle", action="append", default=[], help="only these bundles")
    parser.add_argument("--max-cost", type=float, default=0.80, help="USD for this run")
    parser.add_argument("--trace-rate", type=float, default=0.1, help="share sent to Langfuse")
    parser.add_argument("--resume", type=Path, help="a run folder to go on with")
    parser.add_argument("--second-test-run", metavar="REASON")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    # one line per tool call is too much for a split; the run log and meta.json name replay mode
    for noisy in (
        "httpx",
        "httpx2",
        "mcp",
        "langfuse",
        "mcp_servers",
        "incidentpilot.harness",
        "incidentpilot.agents.tools",
    ):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    if args.resume:
        run_dir = args.resume
        meta = json.loads((run_dir / "meta.json").read_text(encoding="utf-8"))
        if meta["split"] != args.split:
            raise SystemExit(f"{run_dir} is a {meta['split']} run")
        if args.repeats or args.limit or args.bundle:
            raise SystemExit(
                "a resume takes its cases from meta.json: leave out --repeats, --limit, --bundle"
            )
    else:
        run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:4]
        run_dir = RUNS / f"{args.split}-{run_id}"
    if args.split == "test":
        check_test_split(run_dir, bool(args.resume), args.second_test_run)

    if args.resume:
        cases = resumed_cases(meta)
    else:
        cases = split_cases(args.split, args.repeats or 3, args.bundle, args.limit)
    settings, llm_settings = eval_settings(), LLMSettings()
    model = chat_model(llm_settings)
    tracing.configure(tracing.TracingSettings(langfuse_sample_rate=args.trace_rate))
    if not args.resume:
        run_dir.mkdir(parents=True)
        meta = {
            "run": run_dir.name,
            "split": args.split,
            "started": _now(),
            "commit": _commit(),
            "model": model_name(model),
            "temperature": "provider default (not set)",
            "prompts": prompt_versions(),
            "repeats": args.repeats or 3,
            "cases": [c.key for c in cases],
            "max_cost_usd": args.max_cost,
            "trace_rate": args.trace_rate,
            "mode": "replay",
            "auto_approve": "eval:auto-approve",
            "long_term_memory_writes": False,
        }
        (run_dir / "meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    logger.info("%s: %d runs, replay mode, results in %s", run_dir.name, len(cases), run_dir)

    knowledge_settings = KnowledgeSettings()
    llm = LLMClient(llm_settings)
    store = QdrantStore(knowledge_settings.qdrant_url, knowledge_settings.qdrant_collection)
    connections = pool(settings, size=2)
    try:
        with connections.connection() as conn:
            approvals.setup(conn)
        parts = Parts(model, Retriever(store, llm), settings, connections)
        records = run_cases(cases, run_dir.name, parts, run_dir / "runs.jsonl", args.max_cost)
        left = len(cases) - sum(r.status != "infra_error" for r in records)
        if left:
            logger.info("%d runs left; go on with --resume %s", left, run_dir)
            return
        # every workflow run has ended: only now are labels read, to score them
        from incidentpilot.evals.report import write_report

        write_report(run_dir)
    except BudgetUsedError as stop:
        logger.info("stopped: %s; resume after 00:00 UTC with --resume %s", stop, run_dir)
    finally:
        tracing.flush()
        tracing.disable()
        llm.close()
        store.close()
        connections.close()


if __name__ == "__main__":
    main()
