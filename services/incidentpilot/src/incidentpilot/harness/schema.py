"""Check a model's tool arguments against the tool's own input schema before the call leaves the
harness. The servers ignore arguments they do not know, so those are refused here too: otherwise
the model would believe a filter it invented had been applied."""

from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import best_match


class ArgsCheck:
    def __init__(self, schema: dict[str, Any]) -> None:
        self.known = set(schema.get("properties", {}))
        self.validator = Draft202012Validator(schema)

    def problem(self, args: dict[str, Any]) -> str | None:
        unknown = sorted(set(args) - self.known)
        if unknown:
            return f"unknown arguments {unknown}; this tool takes {sorted(self.known)}"
        error = best_match(self.validator.iter_errors(args))
        if error is None:
            return None
        where = ".".join(str(p) for p in error.absolute_path)
        return f"{where}: {error.message}" if where else error.message
