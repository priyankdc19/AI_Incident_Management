"""Writes the committed manifests and freezes the test split (docs/DATASETS.md 5.2, 9).

`splits.json` maps bundle id to split (no fault names). `test_sha256.txt` lists a SHA-256 for every
file of every test bundle and for each test label, so any change to the test split changes it.

Usage: uv run python -m incident_datasets.freeze [--verify]
"""

import argparse
import hashlib
import json
import sys

from incident_datasets.campaign import OUTPUT, ROOT, Paths
from incident_datasets.plan import Split
from incident_datasets.schema import Label, read_jsonl

MANIFESTS = ROOT / "datasets" / "manifests"


def splits_manifest(labels: list[Label]) -> str:
    mapping = {label.bundle_id: label.split.value for label in sorted(labels, key=_by_id)}
    return json.dumps(mapping, indent=1) + "\n"


def test_manifest(paths: Paths, labels: list[Label]) -> str:
    """`sha256  path` lines, sorted, like `sha256sum` output."""
    entries = []
    for label in sorted(labels, key=_by_id):
        if label.split != Split.TEST:
            continue
        directory = paths.bundles / label.bundle_id
        for file in sorted(directory.iterdir()):
            digest = hashlib.sha256(file.read_bytes()).hexdigest()
            entries.append(f"{digest}  bundles/{label.bundle_id}/{file.name}")
        line = label.model_dump_json().encode("utf-8")
        entries.append(f"{hashlib.sha256(line).hexdigest()}  labels/{label.bundle_id}")
    return "\n".join(entries) + "\n"


def _by_id(label: Label) -> str:
    return label.bundle_id


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true", help="check, do not write")
    args = parser.parse_args()
    paths = Paths(OUTPUT)
    labels = read_jsonl(paths.labels, Label)
    files = {
        MANIFESTS / "splits.json": splits_manifest(labels),
        MANIFESTS / "test_sha256.txt": test_manifest(paths, labels),
    }
    if args.verify:
        changed = [p.name for p, text in files.items() if p.read_text(encoding="utf-8") != text]
        print("changed: " + ", ".join(changed) if changed else "manifests match")
        sys.exit(1 if changed else 0)
    MANIFESTS.mkdir(parents=True, exist_ok=True)
    for path, text in files.items():
        path.write_text(text, encoding="utf-8", newline="\n")
        print(f"wrote {path.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
