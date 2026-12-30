"""Blind review of a draft by two models of other families (owner rule, decision 70).

Neither family wrote the draft (Anthropic) or runs the agent (OpenAI). The reviewers get only the
prompt, never the draft; their answers and the prompt are saved for the owner, who decides.
"""

import json
from pathlib import Path
from typing import Any

from openai import OpenAI

from incidentpilot.llm import LLMSettings

REVIEWERS = ("qwen/qwen3.8-max-0902", "google/gemini-omni-1.2-flash")


def review(prompt: str, out: Path) -> dict[str, Any]:
    """Ask each reviewer for one JSON object; save prompt, answers and cost to `out`."""
    settings = LLMSettings()
    client = OpenAI(
        base_url=settings.openrouter_base_url,
        api_key=settings.openrouter_api_key.get_secret_value(),
        timeout=300,
        max_retries=1,
    )
    results: dict[str, Any] = {"prompt": prompt, "reviewers": {}}
    for model in REVIEWERS:
        print(model, "asked", flush=True)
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
        print(model, "done", usage.get("cost"), flush=True)
    out.write_text(json.dumps(results, indent=1), encoding="utf-8")
    return results
