from threading import Event, Thread
from contextlib import nullcontext
from unittest.mock import MagicMock

from src.storage import chroma_store
from src.storage.storage_lock import storage_access


def test_repository_has_chunks_filters_by_repository(monkeypatch):
    collection = MagicMock()
    collection.get.return_value = {"ids": ["chunk-1"], "metadatas": [{}]}
    monkeypatch.setattr(chroma_store, "collection", collection)
    monkeypatch.setattr(chroma_store, "client", object())

    assert chroma_store.repository_has_chunks("repo-a") is True
    collection.get.assert_called_once_with(
        where={"repository": "repo-a"},
        limit=1,
        include=["metadatas"],
    )


def test_repository_has_chunks_returns_false_for_empty_index(monkeypatch):
    collection = MagicMock()
    collection.get.return_value = {"ids": [], "metadatas": []}
    monkeypatch.setattr(chroma_store, "collection", collection)
    monkeypatch.setattr(chroma_store, "client", object())

    assert chroma_store.repository_has_chunks("repo-a") is False


def test_repository_has_chunks_does_not_create_missing_collection(monkeypatch):
    client = MagicMock()
    client.get_collection.side_effect = LookupError("collection missing")
    monkeypatch.setattr(chroma_store, "collection", None)
    monkeypatch.setattr(chroma_store, "client", client)

    try:
        chroma_store.repository_has_chunks("repo-a")
    except LookupError as error:
        assert str(error) == "collection missing"
    else:
        raise AssertionError("a missing collection must remain unavailable")

    client.get_collection.assert_called_once_with(name="code_chunks")
    client.get_or_create_collection.assert_not_called()


def test_repository_has_chunks_propagates_storage_errors(monkeypatch):
    collection = MagicMock()
    collection.get.side_effect = RuntimeError("storage unavailable")
    monkeypatch.setattr(chroma_store, "collection", collection)
    monkeypatch.setattr(chroma_store, "client", object())

    try:
        chroma_store.repository_has_chunks("repo-a")
    except RuntimeError as error:
        assert str(error) == "storage unavailable"
    else:
        raise AssertionError("storage errors must not look like an empty index")


def test_repository_file_count_counts_distinct_files_for_repository(monkeypatch):
    collection = MagicMock()
    collection.get.return_value = {
        "metadatas": [
            {"repository": "repo-a", "file_path": "a.py"},
            {"repository": "repo-a", "file_path": "a.py"},
            {"repository": "repo-a", "file_path": "b.py"},
            {"repository": "repo-b", "file_path": "other.py"},
            {"repository": "repo-a", "file_path": None},
        ]
    }
    monkeypatch.setattr(chroma_store, "storage_access", lambda: nullcontext())
    monkeypatch.setattr(
        chroma_store,
        "_repository_has_collection_unlocked",
        lambda repository: True,
    )
    monkeypatch.setattr(
        chroma_store,
        "get_repository_collection_unlocked",
        lambda repository: collection,
    )

    assert chroma_store.get_repository_file_count("repo-a") == 2
    collection.get.assert_called_once_with(
        where={"repository": "repo-a"},
        include=["metadatas"],
    )


def test_connection_check_does_not_require_or_create_collection(monkeypatch):
    client = MagicMock()
    monkeypatch.setattr(chroma_store, "client", None)
    monkeypatch.setattr(chroma_store, "collection", None)
    monkeypatch.setattr(chroma_store.chromadb, "PersistentClient", lambda **kwargs: client)

    assert chroma_store.check_connection() is True

    client.heartbeat.assert_called_once_with()
    client.get_collection.assert_not_called()
    client.get_or_create_collection.assert_not_called()


def test_reset_callback_registration_is_idempotent(monkeypatch):
    callback = lambda: None
    monkeypatch.setattr(chroma_store, "_reset_callbacks", [])

    chroma_store.register_reset_callback(callback)
    chroma_store.register_reset_callback(callback)

    assert chroma_store._reset_callbacks == [callback]


def test_reset_waits_for_active_storage_operation(monkeypatch):
    from src.retrieval import retriever

    previous_client = chroma_store.client
    previous_collection = chroma_store.collection
    previous_generation = chroma_store.get_storage_generation()
    previous_retriever_client = retriever.client
    previous_retriever_collection = retriever.collection
    entered = Event()
    release = Event()
    reset_started = Event()
    reset_finished = Event()
    monkeypatch.setattr(chroma_store.os.path, "exists", lambda path: True)
    monkeypatch.setattr(chroma_store.shutil, "rmtree", lambda path: None)

    def hold_storage():
        with storage_access():
            entered.set()
            release.wait(timeout=2)

    def reset():
        reset_started.set()
        chroma_store.reset_database()
        reset_finished.set()

    holder = Thread(target=hold_storage)
    resetter = Thread(target=reset)
    holder.start()
    assert entered.wait(timeout=2)
    resetter.start()
    assert reset_started.wait(timeout=2)
    assert not reset_finished.wait(timeout=0.1)

    release.set()
    holder.join(timeout=2)
    resetter.join(timeout=2)

    assert reset_finished.is_set()
    chroma_store.client = previous_client
    chroma_store.collection = previous_collection
    retriever.client = previous_retriever_client
    retriever.collection = previous_retriever_collection
    monkeypatch.setattr(chroma_store, "_storage_generation", previous_generation)
