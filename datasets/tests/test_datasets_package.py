import zipfile
from pathlib import Path

from incident_datasets.package import PARTS, build


def _source(root: Path) -> Path:
    for names in PARTS.values():
        for name in names:
            path = root / name
            if "." in path.name:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("{}\n", encoding="utf-8")
            else:
                (path / "a").mkdir(parents=True, exist_ok=True)
                (path / "a" / "logs.jsonl.gz").write_bytes(b"\x1f\x8b data")
                (path / "a" / "alert.json").write_text("{}", encoding="utf-8")
    return root


def test_the_same_files_give_the_same_checksums(tmp_path: Path) -> None:
    source = _source(tmp_path / "src")
    assert build(source, tmp_path / "one") == build(source, tmp_path / "two")


def test_a_changed_file_changes_its_zip_checksum_only(tmp_path: Path) -> None:
    source = _source(tmp_path / "src")
    before = build(source, tmp_path / "one")
    (source / "labels" / "labels.jsonl").write_text('{"changed": 1}\n', encoding="utf-8")
    after = build(source, tmp_path / "two")
    assert [name for name in before if before[name] != after[name]] == ["labels.zip"]


def test_zips_keep_paths_relative_to_the_output_folder(tmp_path: Path) -> None:
    source = _source(tmp_path / "src")
    build(source, tmp_path / "out")
    with zipfile.ZipFile(tmp_path / "out" / "bundles.zip") as archive:
        assert sorted(archive.namelist()) == ["bundles/a/alert.json", "bundles/a/logs.jsonl.gz"]
