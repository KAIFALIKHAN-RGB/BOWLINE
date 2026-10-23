import json
from concurrent.futures import ThreadPoolExecutor
import subprocess
import sys
from pathlib import Path

from src.utils import index_status


def configure_status_paths(monkeypatch, tmp_path):
    monkeypatch.setattr(index_status, "STATUS_FILE", tmp_path / "index_status.json")
    monkeypatch.setattr(index_status, "LOCK_FILE", tmp_path / "index_status.lock")


def test_import_and_reload_do_not_recover_active_status(tmp_path):
    project_root = Path(__file__).resolve().parents[1]
    script = "\n".join(
        [
            "import importlib, json, sys",
            f"sys.path.insert(0, {str(project_root)!r})",
            "from pathlib import Path",
            "status_file = Path('data/index_status.json')",
            "status_file.parent.mkdir(parents=True)",
            "active = {'active_repo': {'status': 'indexing', 'updated_at': 'before'}}",
            "status_file.write_text(json.dumps(active), encoding='utf-8')",
            "import src.utils.index_status as status_module",
            "importlib.reload(status_module)",
            "assert json.loads(status_file.read_text(encoding='utf-8')) == active",
            "assert not Path('data/index_status.lock').exists()",
        ]
    )

    subprocess.run(
        [sys.executable, "-c", script],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
    )


def test_recovery_marks_queued_and_indexing_as_interrupted_failures(
    monkeypatch,
    tmp_path,
):
    configure_status_paths(monkeypatch, tmp_path)
    index_status.STATUS_FILE.write_text(
        json.dumps(
            {
                "queued_repo": {"status": "queued", "updated_at": "old"},
                "active_repo": {"status": "indexing", "updated_at": "old"},
            }
        ),
        encoding="utf-8",
    )

    index_status.recover_interrupted_indexing()

    for repository in ("queued_repo", "active_repo"):
        record = index_status.get_index_status_record(repository)
        assert record["status"] == "failed"
        assert record["updated_at"] != "old"
        assert "interrupted" in record["detail"].lower()


def test_recovery_preserves_completed_and_failed_statuses(monkeypatch, tmp_path):
    configure_status_paths(monkeypatch, tmp_path)
    existing = {
        "done": {"status": "completed", "updated_at": "done-time"},
        "failed": {"status": "failed", "updated_at": "failed-time"},
    }
    index_status.STATUS_FILE.write_text(json.dumps(existing), encoding="utf-8")

    index_status.recover_interrupted_indexing()

    assert index_status.get_index_status_record("done") == existing["done"]
    assert index_status.get_index_status_record("failed") == existing["failed"]


def test_missing_status_remains_distinct_from_failed(monkeypatch, tmp_path):
    configure_status_paths(monkeypatch, tmp_path)
    index_status.recover_interrupted_indexing()

    assert index_status.get_index_status("missing") == "not_found"
    index_status.set_index_status("failed", "failed")
    assert index_status.get_index_status("failed") == "failed"


def test_status_updates_are_atomic_and_keep_concurrent_records(monkeypatch, tmp_path):
    configure_status_paths(monkeypatch, tmp_path)

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(
            pool.map(
                lambda index: index_status.set_index_status(
                    f"repo-{index}", "completed"
                ),
                range(20),
            )
        )

    records = json.loads(index_status.STATUS_FILE.read_text(encoding="utf-8"))
    assert len(records) == 20
    assert all(record["status"] == "completed" for record in records.values())
    assert list(tmp_path.glob(".index_status.json.*.tmp")) == []
