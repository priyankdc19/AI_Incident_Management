"""Words no agent-visible text may contain: cause words and every fault name, matched whole-word.

Used by the leak-word test and by the dataset leakage check on recorded bundles.
"""

import re

from fault_controller.faults import FaultType

CAUSE_WORDS = (
    "fault",
    "faults",
    "inject",
    "injected",
    "injection",
    "chaos",
    "leak",
    "leaking",
    "leaked",
    "too low",
    "too small",
    "missing index",
    "contention",
    "bad input",
    "spike",
    "paused",
    "broken",
    "sabotage",
)
BANNED = re.compile(
    r"\b("
    + "|".join(
        re.escape(word)
        for word in (*CAUSE_WORDS, *(fault.value.replace("_", " ") for fault in FaultType))
    )
    + r")\b"
)


def normalise(value: str) -> str:
    """Lower case, with identifier separators as spaces, so `conn_reuse_v2` reads as words."""
    return re.sub(r"[_\-./:]+", " ", value).lower()


def leaks(texts: list[str]) -> list[str]:
    return [value for value in texts if BANNED.search(normalise(value))]
