# ruff: noqa: E501 - the prompt is kept exactly as the reviewers received it
"""Blind cross-check of the expected severity per fault by two other model families.

    uv run python scripts/severity_crosscheck.py

Each reviewer sees triage's severity definitions, the platform description and each fault's
mechanism, variants and alert from docs/FAULTS.md. It does not see the draft. Answers are written to
docs/severity_crosscheck.json for the owner, who decides the values (decision 70).
"""

import json
import re
from pathlib import Path
from typing import Any

from openai import OpenAI

from incidentpilot.llm import LLMSettings

ROOT = Path(__file__).resolve().parents[1]
REVIEWERS = ("qwen/qwen3.8-max-0902", "google/gemini-omni-1.2-flash")
OUT = ROOT / "docs" / "severity_crosscheck.json"

PROMPT = """You assign the expected severity of incidents on a small financial platform: a web API
(accounts, transactions, transfers, company financials, currency quotes from an external FX provider), a
background worker that settles and reconciles ledgers, and a Postgres database.

Severity definitions (use exactly these):
{definitions}

For each fault below you are told what it does to the platform and the alert it raises. Judge the impact on
users while the fault is active, as an on-call engineer would after the facts are known. Reply with one JSON
object: {{"<fault>": {{"severity": "sev1|sev2|sev3|sev4", "confidence": "high|low", "reason": "<one sentence>"}}}}
for every fault, and nothing else.

Faults (name | what it does | variants | alert):
{faults}
"""


def definitions() -> str:
    text = (ROOT / "services/incidentpilot/prompts/triage/v1.md").read_text(encoding="utf-8")
    return "\n".join(line.strip() for line in text.splitlines() if re.match(r"\s+- `sev\d`", line))


def faults() -> str:
    lines = (ROOT / "docs/FAULTS.md").read_text(encoding="utf-8").splitlines()
    rows = [line for line in lines if re.match(r"\| \d+ \| `", line)]
    out = []
    for row in rows:
        cells = [c.strip() for c in row.strip("|").split("|")]
        out.append(f"{cells[1].strip('`')} | {cells[3]} | {cells[4]} | {cells[5]}")
    return "\n".join(out)


def main() -> None:
    settings = LLMSettings()
    client = OpenAI(
        base_url=settings.openrouter_base_url,
        api_key=settings.openrouter_api_key.get_secret_value(),
    )
    prompt = PROMPT.format(definitions=definitions(), faults=faults())
    results: dict[str, Any] = {"prompt": prompt, "reviewers": {}}
    for model in REVIEWERS:
        reply = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": prompt}],
            temperature=0,
            response_format={"type": "json_object"},
            extra_body={"usage": {"include": True}},
        )
        text = reply.choices[0].message.content or "{}"
        usage = reply.usage.model_dump() if reply.usage else {}
        results["reviewers"][model] = {
            "answer": json.loads(text[text.find("{") : text.rfind("}") + 1]),
            "cost_usd": usage.get("cost", 0.0),
        }
        print(model, "done", usage.get("cost"))
    OUT.write_text(json.dumps(results, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
