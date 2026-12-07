import os
from datetime import datetime, timedelta
from pathlib import Path

from store_farm.cli import prune_old_artifacts


def test_prune_removes_artifacts_older_than_30_days_and_keeps_the_current_run(tmp_path: Path):
    now = datetime(2026, 12, 7, 18, 0, 0)
    old = tmp_path / "20261106-120000"
    boundary = tmp_path / "20261107-180000"
    recent = tmp_path / "20261107-180001"
    current = tmp_path / "20261207-180000"
    for path in (old, boundary, recent, current):
        path.mkdir()
        (path / "summary.json").write_text("{}", encoding="utf-8")
    stale = tmp_path / "probe"
    stale.mkdir()
    (stale / "screen.png").write_bytes(b"png")
    stale_time = (now - timedelta(days=31)).timestamp()
    os.utime(stale, (stale_time, stale_time))
    fresh_time = now.timestamp()
    os.utime(old, (fresh_time, fresh_time))
    fresh = tmp_path / "notes.txt"
    fresh.write_text("keep", encoding="utf-8")

    removed = prune_old_artifacts(tmp_path, keep=current, now=now)

    assert {path.name for path in removed} == {"20261106-120000", "20261107-180000", "probe"}
    assert not old.exists()
    assert not boundary.exists()
    assert not stale.exists()
    assert recent.is_dir()
    assert current.is_dir()
    assert fresh.is_file()
    assert prune_old_artifacts(tmp_path / "missing", now=now) == []


def test_prune_does_not_delete_the_run_just_written_even_if_its_name_is_old(tmp_path: Path):
    now = datetime(2026, 12, 7, 18, 0, 0)
    current = tmp_path / "20261101-090000"
    current.mkdir()

    removed = prune_old_artifacts(tmp_path, keep=current, now=now)

    assert removed == []
    assert current.is_dir()
