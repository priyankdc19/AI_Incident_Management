"""Release assets (docs/DATASETS.md 9): one zip per part, each with a SHA-256 checksum.

    uv run python -m incident_datasets.package            # build output/release/ and the manifest
    uv run python -m incident_datasets.package --verify   # check downloaded zips

The zips are reproducible (sorted entries, fixed timestamps), so the same recording gives the same
checksums. `datasets/manifests/release_sha256.txt` is committed; the zips go to the GitHub release.
"""

import argparse
import hashlib
import sys
import zipfile
from pathlib import Path

from incident_datasets.campaign import OUTPUT, ROOT

RELEASE = OUTPUT / "release"
MANIFEST = ROOT / "datasets" / "manifests" / "release_sha256.txt"
FIXED_TIME = (2026, 12, 23, 0, 0, 0)

# zip name -> paths inside OUTPUT that go into it
PARTS = {
    "bundles.zip": ["bundles"],
    "labels.zip": ["labels/labels.jsonl", "labels/plan.jsonl"],
    "history_reports.zip": ["history_reports"],
    "campaign.zip": ["campaign.jsonl"],
}


def _files(source: Path, names: list[str]) -> list[Path]:
    files = []
    for name in names:
        path = source / name
        files += sorted(p for p in path.rglob("*") if p.is_file()) if path.is_dir() else [path]
    return files


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def build(source: Path, target: Path) -> dict[str, str]:
    target.mkdir(parents=True, exist_ok=True)
    sums = {}
    for zip_name, names in PARTS.items():
        path = target / zip_name
        with zipfile.ZipFile(path, "w") as archive:
            for file in _files(source, names):
                info = zipfile.ZipInfo(file.relative_to(source).as_posix(), FIXED_TIME)
                # gzip logs are already compressed; everything else is text
                info.compress_type = (
                    zipfile.ZIP_STORED if file.suffix == ".gz" else zipfile.ZIP_DEFLATED
                )
                archive.writestr(info, file.read_bytes())
        sums[zip_name] = _sha256(path)
        print(f"{zip_name}: {path.stat().st_size / 1e6:.0f} MB")
    return sums


def read_manifest() -> dict[str, str]:
    lines = MANIFEST.read_text(encoding="utf-8").splitlines()
    return {name: digest for digest, name in (line.split("  ") for line in lines if line)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    if args.verify:
        bad = [n for n, d in read_manifest().items() if _sha256(RELEASE / n) != d]
        print("release assets match" if not bad else f"mismatch: {', '.join(bad)}")
        sys.exit(1 if bad else 0)
    sums = build(OUTPUT, RELEASE)
    text = "".join(f"{digest}  {name}\n" for name, digest in sums.items())
    (RELEASE / "SHA256SUMS.txt").write_text(text, encoding="utf-8", newline="\n")
    MANIFEST.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {MANIFEST.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
