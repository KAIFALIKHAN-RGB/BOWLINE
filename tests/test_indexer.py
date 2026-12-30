import logging
import json
from unittest.mock import MagicMock
from threading import Event, Thread
import pytest

from src.indexing import indexer
from src.storage.storage_lock import storage_access
from src.utils.storage import repository_chunks_path, safe_repository_name, save_chunks


def test_bounded_batches_report_real_counts_and_preserve_order(monkeypatch):
    from src.utils.index_status import get_progress
    batches = []

    def encode(texts):
        batches.append(len(texts))
        return [[int(text)] for text in texts]

    monkeypatch.setattr(indexer, "get_embeddings", encode)
    chunks = [{"code": str(i)} for i in range(19)]
    pairs = list(indexer._embedded_chunks("batch-demo", chunks))
    assert batches == [8, 8, 3]
    assert pairs == [(chunk, [i]) for i, chunk in enumerate(chunks)]
    assert get_progress("batch-demo") == {"stage": "embedding", "processed": 19, "total": 19}


def test_indexing_reports_summary_through_logging_without_stdout(
    monkeypatch,
    caplog,
    capsys,
    tmp_path,
):
    monkeypatch.setattr(indexer, "load_python_file", lambda path: [])
    monkeypatch.setattr(indexer, "save_repository_path", lambda name, root: None)
    monkeypatch.setattr(indexer, "load_repository_state", lambda name, root=None: {})
    monkeypatch.setattr(
        indexer,
        "get_repository_chunks",
        lambda name: {"documents": [], "metadatas": [], "embeddings": []},
    )
    monkeypatch.setattr(
        indexer,
        "create_repository_generation",
        lambda name: ("staging", MagicMock()),
    )
    monkeypatch.setattr(indexer, "commit_repository_generation", lambda *args: None)
    monkeypatch.setattr(indexer, "cleanup_retired_generations", lambda name: None)
    monkeypatch.setattr(indexer, "save_chunks", lambda chunks, path: None)
    monkeypatch.setattr(
        indexer,
        "save_repository_state",
        lambda name, state, root=None: None,
    )
    monkeypatch.setattr(indexer, "save_repository", lambda name: None)

    with caplog.at_level(logging.INFO, logger="src.indexing.indexer"):
        indexer._run_indexing(str(tmp_path), "sample_repo")

    assert capsys.readouterr().out == ""
    assert any(
        "Indexing summary for sample_repo" in message
        for message in caplog.messages
    )


def test_repository_chunk_exports_are_atomic_and_isolated(tmp_path):
    barrier = Event()
    output_paths = {
        name: tmp_path / "chunks" / f"{name}.json"
        for name in ("repo-a", "repo-b")
    }

    def write_export(name):
        barrier.wait(timeout=2)
        save_chunks(
            [{"repository": name, "code": f"code for {name}"}],
            output_paths[name],
        )

    workers = [
        Thread(target=write_export, args=(name,))
        for name in output_paths
    ]
    for worker in workers:
        worker.start()
    barrier.set()
    for worker in workers:
        worker.join(timeout=2)

    for name, path in output_paths.items():
        assert path.exists()
        assert json.loads(path.read_text(encoding="utf-8")) == [
            {"repository": name, "code": f"code for {name}"}
        ]


def test_repository_chunk_export_names_do_not_collide_after_sanitization():
    first = repository_chunks_path(r"repo/name")
    second = repository_chunks_path(r"repo\name")

    assert first != second
    assert first.name == f"{safe_repository_name(r'repo/name')}.json"
    assert second.name == f"{safe_repository_name(r'repo\name')}.json"


def test_indexer_uses_shared_repository_lock(monkeypatch, tmp_path):
    lock = MagicMock()
    monkeypatch.setattr(indexer, "get_repository_lock", lambda name: lock)
    monkeypatch.setattr(indexer, "_run_indexing", lambda path, name: None)

    indexer._index_codebase(str(tmp_path))

    lock.__enter__.assert_called_once_with()
    lock.__exit__.assert_called_once()


def test_schema_mismatch_never_resets_shared_database(monkeypatch, tmp_path):
    monkeypatch.setattr(indexer, "load_python_file", lambda path: [])
    monkeypatch.setattr(indexer, "save_repository_path", lambda name, root: None)
    monkeypatch.setattr(indexer, "load_repository_state", lambda name, root=None: {})
    monkeypatch.setattr(
        indexer,
        "get_repository_chunks",
        lambda name: {"documents": [], "metadatas": [], "embeddings": []},
    )
    monkeypatch.setattr(
        indexer,
        "create_repository_generation",
        lambda name: ("staging", MagicMock()),
    )
    monkeypatch.setattr(indexer, "commit_repository_generation", lambda *args: None)
    monkeypatch.setattr(indexer, "cleanup_retired_generations", lambda name: None)
    monkeypatch.setattr(
        indexer,
        "reset_database_unlocked",
        lambda: pytest.fail("indexing must not reset the shared database"),
        raising=False,
    )
    monkeypatch.setattr(indexer, "save_chunks", lambda chunks, path: None)
    monkeypatch.setattr(indexer, "save_repository_state", lambda name, state, root=None: None)
    monkeypatch.setattr(indexer, "save_repository", lambda name: None)

    indexer._run_indexing(str(tmp_path), "repo-a")


def test_indexing_skips_files_with_invalid_python_syntax(
    monkeypatch,
    caplog,
    tmp_path,
):
    broken = tmp_path / "broken.py"
    broken.write_text("def broken(:\n    pass\n", encoding="utf-8")
    valid = tmp_path / "valid.py"
    valid.write_text("def ok():\n    return 1\n", encoding="utf-8")

    saved = {}
    monkeypatch.setattr(indexer, "load_python_file", lambda path: [str(broken), str(valid)])
    monkeypatch.setattr(indexer, "save_repository_path", lambda name, root: None)
    monkeypatch.setattr(indexer, "load_repository_state", lambda name, root=None: {})
    monkeypatch.setattr(
        indexer,
        "get_repository_chunks",
        lambda name: {"documents": [], "metadatas": [], "embeddings": []},
    )
    monkeypatch.setattr(
        indexer,
        "create_repository_generation",
        lambda name: ("staging", MagicMock()),
    )
    monkeypatch.setattr(indexer, "commit_repository_generation", lambda *args: None)
    monkeypatch.setattr(indexer, "cleanup_retired_generations", lambda name: None)
    monkeypatch.setattr(
        indexer, "save_chunks", lambda chunks, path: saved.setdefault("chunks", chunks)
    )
    monkeypatch.setattr(indexer, "save_repository_state", lambda name, state, root=None: None)
    monkeypatch.setattr(indexer, "save_repository", lambda name: None)
    monkeypatch.setattr(indexer, "get_embeddings", lambda texts: [[0.1, 0.2] for code in texts])

    with caplog.at_level(logging.WARNING, logger="src.indexing.indexer"):
        indexer._run_indexing(str(tmp_path), "sample_repo")

    assert [
        chunk["name"] for chunk in saved["chunks"]
    ] == ["ok"]
    assert any(
        "Skipping file with invalid Python syntax: broken.py" in message
        for message in caplog.messages
    )
