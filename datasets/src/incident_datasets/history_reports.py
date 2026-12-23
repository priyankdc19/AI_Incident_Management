"""History reports: an LLM writes a postmortem for each history run (DATASETS.md 8, decision 17).

The model sees only an evidence digest built here from the bundle plus the label's cause and fix.
A report is rejected if it uses a number or a quote that is not in the digest, or says how the
incident was made.

    uv run python -m incident_datasets.history_reports pilot   # 10 reports, one per fault
    uv run python -m incident_datasets.history_reports all     # every history run not yet written
"""

import argparse
import gzip
import hashlib
import json
import re
import statistics
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel, ValidationError

from fault_controller.faults import FaultType
from incident_datasets.campaign import OUTPUT, ROOT, Paths
from incident_datasets.plan import Split
from incident_datasets.schema import Label, read_jsonl
from incident_datasets.sources import read_env

MODEL = "mistralai/mistral-5-flash-20261217"
REASONING_EFFORT = "medium"
PROMPT_VERSION = "history-report-v2"
PILOT_SIZE = 10
CHANGE_LOOKBACK_S = 3600
TOP_MESSAGES = 6
BASELINE_S = 300  # the campaign's quiet period: load running, nothing broken
ATTEMPTS = 2

SYSTEM = """You write blameless incident postmortems for the on-call team of a small payments
platform (services: demo-api, demo-worker, a Postgres database and an external FX rate provider).
You are given the evidence recorded during one incident and the confirmed root cause and fix.

Rules:
- Use only facts from the evidence. Copy every number and time exactly as written there; do not
  round, convert or compute new numbers. Put text in double quotes only when it is copied exactly
  from the evidence.
- Times are UTC, written HH:MM:SS as in the evidence. A timeline entry gets a time only if that
  time is in the evidence (alert, change, problem start); describe the team's checks in the summary
  or the evidence list, without a time.
- Explain the mechanism: how the root cause produced the symptoms. Name the metrics and log
  messages that changed most between "5 min before" and "during" (for example a request rate that
  jumped, a pool that filled up, a rate that fell to zero) and say why each points to the cause.
- Write as a real team would after investigating: what was seen, what was checked, what the cause
  was.
- Do not describe how the incident was caused beyond the confirmed root cause; never suggest it
  was staged, simulated or a test.
- Keep it short: summary 2-3 sentences, 4-8 timeline entries, 3-6 evidence points, 2-4
  prevention items.

Answer with one JSON object with these keys:
"title" (string), "summary" (string),
"timeline" (list of {"time": "HH:MM:SS", "event": string}),
"evidence" (list of strings: the observations that pointed to the cause),
"first_hypothesis" (string or null; see the instruction in the request),
"root_cause" (string), "fix" (string), "prevention" (list of strings)."""

WRONG_FIRST = """Set "first_hypothesis" to a plausible but wrong first explanation the team
checked before finding the real cause (for example a recent unrelated change, or a symptom
mistaken for the cause), and say in one sentence which evidence ruled it out. Do not give it a time
or a timeline entry of its own."""
RIGHT_FIRST = 'Set "first_hypothesis" to null: the team found the cause directly.'

# Words that would say the incident was staged, and identifiers from the recording.
FORBIDDEN = re.compile(
    r"\b(inject\w*|fault controller|chaos|simulat\w*|staged|deliberate\w*|ground truth|test run)\b",
    re.IGNORECASE,
)
NUMBER = re.compile(r"\d+(?:\.\d+)?")
QUOTE = re.compile(r"\"([^\"]{4,})\"")


class TimelineEntry(BaseModel):
    time: str
    event: str


class Postmortem(BaseModel):
    title: str
    summary: str
    timeline: list[TimelineEntry]
    evidence: list[str]
    first_hypothesis: str | None
    root_cause: str
    fix: str
    prevention: list[str]


class Usage(BaseModel):
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float


class HistoryReport(BaseModel):
    """`history_reports/<bundle_id>.json`; the metadata fields become Qdrant payload in Phase 4."""

    bundle_id: str
    source_type: str = "history_report"
    group: str
    root_cause_code: str
    alert: str
    model: str
    reasoning_effort: str
    prompt_version: str
    wrong_first_hypothesis: bool
    generated_at: str
    attempts: int
    rejected_draft_problems: list[str]
    seconds: float
    usage: Usage
    report: Postmortem


def _time(value: str | float) -> datetime:
    if isinstance(value, float | int):
        return datetime.fromtimestamp(value, UTC)
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _clock(value: str | float) -> str:
    return _time(value).strftime("%H:%M:%S")


def _num(value: float) -> str:
    return f"{value:.3g}" if abs(value) < 1000 else str(round(value))


def _read(bundle: Path, name: str) -> Any:
    return json.loads((bundle / name).read_text(encoding="utf-8"))


def _metrics(bundle: Path, began: float, observed: float) -> list[str]:
    lines = []
    for name, query in _read(bundle, "metrics.json")["queries"].items():
        if name == "alerts":
            continue
        for series in query["result"]["result"]:
            extra = {
                k: v
                for k, v in series["metric"].items()
                if k not in {"__name__", "instance", "job", "service"}
            }
            label = name + (f" {extra}" if extra else "")
            points = [(float(t), float(v)) for t, v in series["values"] if v not in {"NaN", "+Inf"}]
            before = [v for t, v in points if began - BASELINE_S <= t < began]
            during = [v for t, v in points if began <= t <= observed]
            if not before or not during:
                continue
            lines.append(
                f"- {label}: 5 min before median {_num(statistics.median(before))}; during min "
                f"{_num(min(during))}, max {_num(max(during))}, last {_num(during[-1])}"
            )
    return lines


def _logs(bundle: Path, began: float, observed: float) -> list[str]:
    span = observed - began
    before: Counter[tuple[str, str, str]] = Counter()
    during: Counter[tuple[str, str, str]] = Counter()
    with gzip.open(bundle / "logs.jsonl.gz", "rt", encoding="utf-8") as rows:
        for row in rows:
            entry = json.loads(row)
            if entry["level"] == "info":
                continue
            t = _time(entry["ts"]).timestamp()
            message = json.loads(entry["line"]).get("message", "")
            key = (entry["service"], entry["level"], message[:160])
            if began <= t <= observed:
                during[key] += 1
            elif began - span <= t < began:
                before[key] += 1
    lines = [
        f"(counts in the {round(span)} s after the problem began vs the same length just before)"
    ]
    for (service, level, message), count in during.most_common(TOP_MESSAGES):
        lines.append(
            f'- {service} {level} "{message}": {count} (before: {before[service, level, message]})'
        )
    return lines


def _db(bundle: Path, began: float, observed: float) -> list[str]:
    samples = [json.loads(line) for line in (bundle / "db_activity.jsonl").read_text().splitlines()]
    lines = []
    for title, chosen in (
        (
            "5 min before",
            [s for s in samples if began - BASELINE_S <= _time(s["ts"]).timestamp() < began],
        ),
        ("during", [s for s in samples if began <= _time(s["ts"]).timestamp() <= observed]),
    ):
        if not chosen:
            continue
        states = Counter[str]()
        for sample in chosen:
            for session in sample["sessions"]:
                states[f"{session['application_name'] or 'other'} {session['state']}"] += 1
        typical = ", ".join(f"{k}: {_num(v / len(chosen))}" for k, v in states.most_common(6))
        sessions = [s for sample in chosen for s in sample["sessions"]]
        oldest = max((s["transaction_age_s"] or 0 for s in sessions), default=0)
        blocked = max(sum(1 for s in sample["sessions"] if s["blocked_by"]) for sample in chosen)
        lines.append(
            f"- {title} ({len(chosen)} samples): average sessions {typical}; "
            f"oldest open transaction {_num(oldest)} s; "
            f"most sessions waiting on a lock at once {blocked}"
        )
    busy = [
        s
        for sample in samples
        if began <= _time(sample["ts"]).timestamp() <= observed
        for s in sample["sessions"]
        if s["state"] != "idle"
    ]
    slowest: dict[str, dict[str, Any]] = {}
    for session in sorted(busy, key=lambda s: -(s["query_age_s"] or 0)):
        slowest.setdefault(" ".join(session["query"].split())[:160], session)
    for query, session in list(slowest.items())[:3]:
        who = f"pid {session['pid']} {session['application_name']} {session['state']}"
        age = _num(session["query_age_s"] or 0)
        blockers = session["blocked_by"]
        lines.append(f'- slowest during: {who} for {age} s, blocked by {blockers}: "{query}"')
    return lines


def evidence(bundle: Path, label: Label) -> str:
    """A text digest of the bundle around the incident; the only facts the model may use."""
    began = _time(label.injected_at).timestamp()
    observed = _time(label.observed_at).timestamp()
    alert = _read(bundle, "alert.json")
    firing = [a for a in alert["alerts"] if a["status"] == "firing"]
    changes = [
        c
        for c in _read(bundle, "changes.json")
        if observed - CHANGE_LOOKBACK_S <= _time(c["occurred_at"]).timestamp() <= observed
    ]
    config = _read(bundle, "config.json")
    config_text = (
        json.dumps(config["config"], sort_keys=True)
        if config["ok"]
        else f"could not be read from the API: {config['error']}"
    )
    indexes: dict[str, list[str]] = {}
    for index in _read(bundle, "db_schema.json"):
        indexes.setdefault(index["table"], []).append(index["index"])
    sections = [
        "## Alert",
        *(
            f"- {a['labels']['alertname']} fired at {_clock(a['startsAt'])}: "
            f'"{a["annotations"]["summary"]}" (value {a["annotations"].get("value", "not shown")})'
            for a in firing
        ),
        f"- the problem began at {_clock(began)}; the alert fired {label.fired_after_s} s later; "
        f"the service recovered {label.recovered_after_s} s after the fix",
        "## Changes in the hour before (time, kind, actor, description)",
        *(
            f'- {_clock(c["occurred_at"])} {c["kind"]} by {c["actor"]}: "{c["description"]}"'
            for c in changes
        ),
        "## Configuration at the time",
        config_text,
        "## Database indexes per table",
        *(f"- {table}: {', '.join(names)}" for table, names in sorted(indexes.items())),
        "## Metrics",
        *_metrics(bundle, began, observed),
        "## Warning and error logs",
        *_logs(bundle, began, observed),
        "## Database sessions",
        *_db(bundle, began, observed),
        "## Confirmed root cause and fix",
        f"- root cause: {label.expected_root_cause}",
        f"- fix applied: {json.dumps(label.expected_proposal, sort_keys=True)}",
    ]
    return "\n".join(sections)


def wrong_first(bundle_id: str) -> bool:
    """About a quarter of reports describe a wrong first hypothesis; fixed per bundle."""
    return hashlib.sha256(bundle_id.encode()).digest()[0] % 4 == 0


def _texts(value: Any, key: str = "") -> list[tuple[str, str]]:
    if isinstance(value, dict):
        return [item for k, v in value.items() for item in _texts(v, k)]
    if isinstance(value, list):
        return [item for v in value for item in _texts(v, key)]
    return [(key, value)] if isinstance(value, str) else []


def problems(report: Postmortem, digest: str, label: Label) -> list[str]:
    """Invented numbers or quotes, and words or identifiers that must not appear."""
    texts = [value for _, value in _texts(report.model_dump())]
    text = "\n".join(texts)
    known = set(NUMBER.findall(digest))
    found = [
        f"number {n} is not in the evidence" for n in sorted(set(NUMBER.findall(text)) - known)
    ]
    flat = " ".join(digest.split())
    for quote in QUOTE.findall(text):
        if " ".join(quote.split()) not in flat:
            found.append(f'quote "{quote[:80]}" is not in the evidence')
    found += [f"forbidden word {m.group(0)!r}" for m in FORBIDDEN.finditer(text)]
    banned_ids = [label.controller_run_id, str(label.seed), str(label.noise_seed)]
    banned_ids += [fault.value for fault in FaultType]
    found += [f"identifier {i!r}" for i in banned_ids if i in text]
    return found


def _ask(
    client: httpx.Client, messages: list[dict[str, str]], model: str, effort: str
) -> tuple[str, Usage]:
    request = {
        "model": model,
        "reasoning": {"effort": effort},
        "messages": messages,
        "temperature": 0.3,
        "seed": 7,
        "response_format": {"type": "json_object"},
        "usage": {"include": True},
    }
    try:
        response = client.post("/chat/completions", json=request)
    except httpx.TransportError:
        # A dropped connection mid-answer: ask once more (it only costs the repeated request).
        response = client.post("/chat/completions", json=request)
    response.raise_for_status()
    body = response.json()
    usage = body["usage"]
    return body["choices"][0]["message"]["content"], Usage(
        prompt_tokens=usage["prompt_tokens"],
        completion_tokens=usage["completion_tokens"],
        cost_usd=usage.get("cost", 0.0),
    )


def generate(
    client: httpx.Client,
    bundle: Path,
    label: Label,
    model: str = MODEL,
    effort: str = REASONING_EFFORT,
) -> tuple[HistoryReport | None, str]:
    """One report; a rejected draft is sent back once with the problems listed."""
    started = time.monotonic()
    digest = evidence(bundle, label)
    wrong = wrong_first(label.bundle_id)
    messages = [
        {"role": "system", "content": SYSTEM},
        {
            "role": "user",
            "content": f"{WRONG_FIRST if wrong else RIGHT_FIRST}\n\n# Evidence\n{digest}",
        },
    ]
    total = Usage(prompt_tokens=0, completion_tokens=0, cost_usd=0.0)
    issues: list[str] = []
    rejected: list[str] = []
    for attempt in range(1, ATTEMPTS + 1):
        content, usage = _ask(client, messages, model, effort)
        total = Usage(
            prompt_tokens=total.prompt_tokens + usage.prompt_tokens,
            completion_tokens=total.completion_tokens + usage.completion_tokens,
            cost_usd=total.cost_usd + usage.cost_usd,
        )
        try:
            report = Postmortem.model_validate_json(content)
        except ValidationError as error:
            issues = [f"not valid JSON for the schema: {error.errors()[0]['msg']}"]
        else:
            issues = problems(report, digest, label)
            if wrong and report.first_hypothesis is None:
                issues.append("first_hypothesis is missing")
            if not issues:
                return HistoryReport(
                    bundle_id=label.bundle_id,
                    group=label.group,
                    root_cause_code=label.root_cause_code,
                    alert=label.alert,
                    model=model,
                    reasoning_effort=effort,
                    prompt_version=PROMPT_VERSION,
                    wrong_first_hypothesis=wrong,
                    generated_at=datetime.now(UTC).isoformat(),
                    attempts=attempt,
                    rejected_draft_problems=rejected,
                    seconds=round(time.monotonic() - started, 1),
                    usage=total,
                    report=report,
                ), ""
        rejected += issues
        messages += [
            {"role": "assistant", "content": content},
            {
                "role": "user",
                "content": "Fix these problems and answer again:\n- " + "\n- ".join(issues),
            },
        ]
    return None, f"{label.bundle_id}: rejected ({'; '.join(issues)}), ${total.cost_usd:.4f}"


def pilot_labels(labels: list[Label]) -> list[Label]:
    """The first history run of each of the first ten faults, in plan order."""
    first: dict[str, Label] = {}
    for label in sorted(labels, key=lambda item: item.plan_row):
        first.setdefault(label.fault_type.value, label)
    return list(first.values())[:PILOT_SIZE]


def markdown(item: HistoryReport) -> str:
    r = item.report
    lines = [
        f"## {r.title}",
        f"`{item.bundle_id}` · {item.alert} · {item.root_cause_code} · "
        f"wrong first hypothesis: {item.wrong_first_hypothesis} · ${item.usage.cost_usd:.4f} · "
        f"{item.seconds} s · {item.attempts} attempt(s)",
        "",
        r.summary,
        "",
        "**Timeline**",
        *(f"- {e.time} {e.event}" for e in r.timeline),
        "",
        "**Evidence**",
        *(f"- {e}" for e in r.evidence),
        "",
        f"**First hypothesis:** {r.first_hypothesis}" if r.first_hypothesis else "",
        f"**Root cause:** {r.root_cause}",
        "",
        f"**Fix:** {r.fix}",
        "",
        "**Prevention**",
        *(f"- {p}" for p in r.prevention),
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=["pilot", "all"])
    args = parser.parse_args()
    paths = Paths(OUTPUT)
    target = paths.root / "history_reports"
    target.mkdir(exist_ok=True)
    history = [label for label in read_jsonl(paths.labels, Label) if label.split == Split.HISTORY]
    chosen = pilot_labels(history) if args.kind == "pilot" else history
    env = read_env(ROOT / ".env")
    client = httpx.Client(
        base_url=env["OPENROUTER_BASE_URL"],
        headers={"Authorization": f"Bearer {env['OPENROUTER_API_KEY']}"},
        timeout=180,
    )
    written, failed, cost = [], [], 0.0
    for label in chosen:
        path = target / f"{label.bundle_id}.json"
        if path.exists():
            written.append(HistoryReport.model_validate_json(path.read_text(encoding="utf-8")))
            continue
        item, failure = generate(client, paths.bundles / label.bundle_id, label)
        if item is None:
            failed.append(failure)
            print(failure)
            continue
        path.write_text(item.model_dump_json(indent=1), encoding="utf-8", newline="\n")
        cost += item.usage.cost_usd
        written.append(item)
        print(f"{label.fault_type.value}: written, ${item.usage.cost_usd:.4f}")
    review = target / f"{args.kind}_review.md"
    header = [
        f"# History reports ({args.kind}): {len(written)} written, {len(failed)} rejected",
        f"Model `{MODEL}` (reasoning {REASONING_EFFORT}), prompt `{PROMPT_VERSION}`. "
        f"Cost this run ${cost:.4f}; "
        f"total for these reports ${sum(i.usage.cost_usd for i in written):.4f}.",
        "",
        *failed,
        "",
    ]
    review.write_text(
        "\n".join(header + [markdown(i) for i in written]), encoding="utf-8", newline="\n"
    )
    print(f"{len(written)} written, {len(failed)} rejected, ${cost:.4f}; review: {review}")


if __name__ == "__main__":
    main()
