"""Arguments that are credentials: the audit log and traces record them only as present."""

from typing import Any

# a token is a credential, even a one-time one
SECRET_ARGS = frozenset({"approval_token"})
REDACTED = "<redacted>"


def redact(value: Any) -> Any:
    """`value` with every secret argument replaced, at any depth."""
    if isinstance(value, dict):
        return {k: REDACTED if k in SECRET_ARGS else redact(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [redact(v) for v in value]
    return value
