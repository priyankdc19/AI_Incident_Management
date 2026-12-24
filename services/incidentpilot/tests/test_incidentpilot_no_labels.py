"""Agents cannot read ground truth: no runtime module imports the fault controller or the dataset
package, or names a label file or the ground-truth schema (AGENTS.md). The evaluation runner
(`incidentpilot.evals`) is the one part allowed to read labels, and is excluded."""

import ast
import json
import subprocess
import sys
from pathlib import Path

SOURCE = Path(__file__).parents[1] / "src" / "incidentpilot"
RUNTIME = [
    "incidentpilot.api.__main__",
    "incidentpilot.api.app",
    "incidentpilot.agents.build",
    "incidentpilot.memory",
    "incidentpilot.workflow.run",
    "incidentpilot.knowledge.index",
]
FORBIDDEN_PACKAGES = ("fault_controller", "incident_datasets")
FORBIDDEN_TEXT = ("labels.jsonl", "labels.zip", "ground_truth", "fault_runs")


def _runtime_files() -> list[Path]:
    return [p for p in SOURCE.rglob("*.py") if "evals" not in p.relative_to(SOURCE).parts]


def test_runtime_imports_load_no_label_or_fault_controller_code() -> None:
    code = (
        "import importlib, json, sys\n"
        f"for name in {RUNTIME!r}: importlib.import_module(name)\n"
        "print(json.dumps(sorted(sys.modules)))"
    )
    result = subprocess.run(  # noqa: S603 - the current interpreter and fixed code
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, timeout=120
    )
    loaded = json.loads(result.stdout.strip().splitlines()[-1])
    assert [m for m in loaded if m.split(".")[0] in FORBIDDEN_PACKAGES] == []


def test_runtime_source_never_imports_or_names_ground_truth() -> None:
    files = _runtime_files()
    assert len(files) > 20
    for path in files:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                names = []
            assert not [n for n in names if n.split(".")[0] in FORBIDDEN_PACKAGES], path
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                assert not [t for t in FORBIDDEN_TEXT if t in node.value], path
