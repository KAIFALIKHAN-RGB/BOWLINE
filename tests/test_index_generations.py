from pathlib import Path
import json

import pytest

from src.indexing import indexer
from src.storage import chroma_store
from src.storage import storage_lock
from src.utils import file_hash, index_state, repository_indexes
from src.utils import repositories


class FakeCollection:
    def __init__(self, name):
        self.name = name
        self.rows = {}
        self.fail_upsert = False
        self.queries = 0

    def upsert(self, ids, documents, embeddings, metadatas):
        if self.fail_upsert:
            self.fail_upsert = False
            raise RuntimeError("injected Chroma upsert failure")
        for chunk_id, document, embedding, metadata in zip(
            ids, documents, embeddings, metadatas
        ):
            self.rows[chunk_id] = {
                "document": document,
                "embedding": list(embedding),
                "metadata": dict(metadata),
            }

    def get(self, where=None, include=None, limit=None):
        rows = list(self.rows.items())
        if where and "repository" in where:
            rows = [
                row for row in rows
                if row[1]["metadata"].get("repository") == where["repository"]
            ]
        if limit is not None:
            rows = rows[:limit]
        result = {"ids": [chunk_id for chunk_id, _ in rows]}
        if include is None or "documents" in include:
            result["documents"] = [row["document"] for _, row in rows]
        if include is None or "metadatas" in include:
            result["metadatas"] = [row["metadata"] for _, row in rows]
        if include is None or "embeddings" in include:
            result["embeddings"] = [row["embedding"] for _, row in rows]
        return result

    def count(self):
        return len(self.rows)

    def delete(self, where=None):
        if where and "repository" in where:
            repository = where["repository"]
            self.rows = {
                chunk_id: row
                for chunk_id, row in self.rows.items()
                if row["metadata"].get("repository") != repository
            }

    def query(self, query_embeddings, n_results, where=None):
        self.queries += 1
        result = self.get(where=where)
        documents = result.get("documents", [])[:n_results]
        metadatas = result.get("metadatas", [])[:n_results]
        return {
            "documents": [documents],
            "metadatas": [metadatas],
            "distances": [[0.1] * len(documents)],
        }


class FakeClient:
    def __init__(self):
        self.collections = {}

    def list_collections(self):
        return [type("CollectionInfo", (), {"name": name}) for name in self.collections]

    def create_collection(self, name, metadata=None):
        collection = FakeCollection(name)
        self.collections[name] = collection
        return collection

    def get_collection(self, name):
        if name not in self.collections:
            raise LookupError(f"collection {name} missing")
        return self.collections[name]

    def get_or_create_collection(self, name, metadata=None):
        return self.collections.setdefault(name, FakeCollection(name))

    def delete_collection(self, name):
        self.collections.pop(name, None)


@pytest.fixture
def isolated_indexing(monkeypatch, tmp_path):
    manifest_path = tmp_path / "repository_indexes.json"
    monkeypatch.setattr(repository_indexes, "MANIFEST_FILE", manifest_path)
    monkeypatch.setattr(repository_indexes, "LOCK_FILE", tmp_path / "manifest.lock")
    monkeypatch.setattr(index_state, "STATE_FILE", tmp_path / "hashes.json")
    monkeypatch.setattr(index_state, "LOCK_FILE", tmp_path / "hashes.lock")
    monkeypatch.setattr(storage_lock, "LOCK_FILE", str(tmp_path / "storage.lock"))
    monkeypatch.setattr(repositories, "REPO_FILE", str(tmp_path / "repos.json"))
    monkeypatch.setattr(repositories, "LOCK_FILE", str(tmp_path / "repos.lock"))
    monkeypatch.setattr(indexer, "save_repository_path", lambda name, root: None)
    client = FakeClient()
    monkeypatch.setattr(chroma_store, "client", client)
    monkeypatch.setattr(chroma_store, "collection", None)
    monkeypatch.setattr(indexer, "save_chunks", lambda chunks, path: None)
    monkeypatch.setattr(indexer, "save_repository", lambda name: None)
    return client


def test_managed_sources_keep_real_lines_without_inventing_symbols(isolated_indexing, tmp_path, monkeypatch):
    from src.ingestion import github_import
    monkeypatch.setattr(github_import, "MANAGED_DIR", tmp_path)
    monkeypatch.setattr(indexer, "get_embeddings", lambda texts: [[1.0, 2.0] for _ in texts])
    root = tmp_path / "repo"
    root.mkdir()
    for name in ["README.md", "demo.js", "demo.java", "demo.css", "index.html", "app.py"]:
        (root / name).write_text("x = 1\n" * 33, encoding="utf-8")
    (root / ".env").write_text("ignored", encoding="utf-8")
    indexer._run_indexing(str(root), "repo")
    rows = isolated_indexing.get_collection(repository_indexes.get_active_collection_name("repo")).get()
    assert len(rows["documents"]) == 12
    for meta in rows["metadatas"]:
        assert meta["name"] == "<module>" and meta["file_path"] != ".env"
        assert (meta["start_line"], meta["end_line"]) in {(1, 32), (33, 33)}


def test_failed_reindex_preserves_active_generation_then_retry_switches(
    isolated_indexing,
    monkeypatch,
    tmp_path,
):
    repository = tmp_path / "repo"
    repository.mkdir()
    source = repository / "module.py"
    source.write_text(
        "def alpha():\n    return 'old-a'\n\n"
        "def beta():\n    return 'old-b'\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(indexer, "get_embeddings", lambda texts: [[float(len(code)), 1.0] for code in texts])
    indexer._run_indexing(str(repository), "repo")

    first_generation = repository_indexes.get_active_collection_name("repo")
    old_collection = isolated_indexing.get_collection(first_generation)
    old_documents = old_collection.get()["documents"]
    assert len(old_documents) == 2

    # This project extracts both function nodes; retain the exact prior snapshot.
    old_documents = list(old_collection.get()["documents"])
    source.write_text(
        "def alpha():\n    return 'new-a'\n\n"
        "def beta():\n    return 'new-b'\n",
        encoding="utf-8",
    )
    calls = 0

    def fail_halfway(code):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("injected embedding failure")
        return [float(len(code)), 2.0]

    monkeypatch.setattr(indexer, "get_embeddings", lambda texts: [fail_halfway(code) for code in texts])
    with pytest.raises(RuntimeError, match="injected embedding failure"):
        indexer._run_indexing(str(repository), "repo")

    assert repository_indexes.get_active_collection_name("repo") == first_generation
    assert old_collection.get()["documents"] == old_documents
    from src.retrieval import retriever
    monkeypatch.setattr(retriever, "get_embedding", lambda query: [1.0, 2.0])
    prior_query = retriever.search("alpha", repository="repo", threshold=0)
    assert "old-a" in " ".join(item["code"] for item in prior_query["results"])

    monkeypatch.setattr(indexer, "get_embeddings", lambda texts: [[float(len(code)), 2.0] for code in texts])
    indexer._run_indexing(str(repository), "repo")
    second_generation = repository_indexes.get_active_collection_name("repo")
    assert second_generation != first_generation
    assert "new-a" in " ".join(isolated_indexing.get_collection(second_generation).get()["documents"])
    assert "new-b" in " ".join(isolated_indexing.get_collection(second_generation).get()["documents"])
    retry_query = retriever.search("alpha", repository="repo", threshold=0)
    assert "new-a" in " ".join(item["code"] for item in retry_query["results"])
    assert first_generation not in isolated_indexing.collections


def test_unchanged_files_reuse_vectors_without_embedding(isolated_indexing, monkeypatch, tmp_path):
    repository = tmp_path / "repo"
    repository.mkdir()
    (repository / "module.py").write_text("def keep():\n    return 1\n", encoding="utf-8")
    monkeypatch.setattr(indexer, "get_embeddings", lambda texts: [[1.0, 2.0] for code in texts])
    indexer._run_indexing(str(repository), "repo")
    before = repository_indexes.get_active_collection_name("repo")

    monkeypatch.setattr(
        indexer,
        "get_embeddings",
        lambda code: pytest.fail("unchanged file must not be embedded"),
    )
    indexer._run_indexing(str(repository), "repo")

    after = repository_indexes.get_active_collection_name("repo")
    assert after != before
    assert isolated_indexing.get_collection(after).count() == 1


def test_legacy_shared_index_and_absolute_hash_migrate_without_reembedding(
    isolated_indexing,
    monkeypatch,
    tmp_path,
):
    repository = tmp_path / "repo"
    repository.mkdir()
    source = repository / "module.py"
    source.write_text("def keep():\n    return 1\n", encoding="utf-8")
    legacy = isolated_indexing.create_collection("code_chunks")
    legacy.upsert(
        ids=[f"{source}:1:2"],
        documents=["def keep():\n    return 1"],
        embeddings=[[0.3, 0.7]],
        metadatas=[{
            "repository": "repo",
            "file_path": str(source),
            "name": "keep",
            "type": "FunctionDef",
            "start_line": 1,
            "end_line": 2,
            "parameters": "",
            "parent_class": "None",
            "return_type": "None",
        }],
    )
    index_state.save_index_state({str(source): file_hash.get_hash_file(source)})
    monkeypatch.setattr(
        indexer,
        "get_embeddings",
        lambda code: pytest.fail("legacy unchanged file should reuse its vector"),
    )

    indexer._run_indexing(str(repository), "repo")

    active_name = repository_indexes.get_active_collection_name("repo")
    active = isolated_indexing.get_collection(active_name)
    assert active.get()["metadatas"][0]["file_path"] == "module.py"
    assert index_state.load_index_state() == {
        "repo/module.py": file_hash.get_hash_file(source)
    }
    assert legacy.get(where={"repository": "repo"})["ids"] == []


def test_relative_legacy_paths_copy_unchanged_chunks_into_generation(
    isolated_indexing,
    monkeypatch,
    tmp_path,
):
    repository = tmp_path / "repo"
    repository.mkdir()
    source = repository / "module.py"
    source.write_text("def keep():\n    return 1\n", encoding="utf-8")
    legacy = isolated_indexing.create_collection("code_chunks")
    legacy.upsert(
        ids=["repo\\module.py:1:2"],
        documents=["def keep():\n    return 1"],
        embeddings=[[0.5, 0.5]],
        metadatas=[{
            "repository": "repo",
            "file_path": "repo/module.py",
            "name": "keep",
            "type": "FunctionDef",
            "start_line": 1,
            "end_line": 2,
            "parameters": "",
            "parent_class": "None",
            "return_type": "None",
        }],
    )
    index_state.save_index_state({"repo\\module.py": file_hash.get_hash_file(source)})
    monkeypatch.setattr(
        indexer,
        "get_embeddings",
        lambda code: pytest.fail("unchanged legacy chunk should reuse its vector"),
    )

    indexer._run_indexing(str(repository), "repo")

    active_name = repository_indexes.get_active_collection_name("repo")
    active = isolated_indexing.get_collection(active_name)
    assert active.get()["documents"] == ["def keep():\n    return 1"]
    assert active.get()["metadatas"][0]["file_path"] == "module.py"
    assert legacy.get(where={"repository": "repo"})["ids"] == []


def test_chroma_failure_during_staging_keeps_old_generation(isolated_indexing, monkeypatch, tmp_path):
    repository = tmp_path / "repo"
    repository.mkdir()
    source = repository / "module.py"
    source.write_text("def keep():\n    return 1\n", encoding="utf-8")
    monkeypatch.setattr(indexer, "get_embeddings", lambda texts: [[1.0, 2.0] for code in texts])
    indexer._run_indexing(str(repository), "repo")
    active = repository_indexes.get_active_collection_name("repo")
    old_hash = index_state.load_repository_state("repo", repository)
    source.write_text("def keep():\n    return 2\n", encoding="utf-8")
    assert index_state.load_repository_state("repo", repository) == old_hash
    assert file_hash.get_hash_file(source) != old_hash["repo/module.py"]

    original_create = indexer.create_repository_generation

    def create_failing_generation(name):
        generation, collection = original_create(name)
        collection.fail_upsert = True
        return generation, collection

    monkeypatch.setattr(indexer, "create_repository_generation", create_failing_generation)
    with pytest.raises(RuntimeError, match="injected Chroma upsert failure"):
        indexer._run_indexing(str(repository), "repo")

    assert repository_indexes.get_active_collection_name("repo") == active
    assert list(repository_indexes.get_manifest_snapshot()["staging"].get("repo", [])) == []
    assert isolated_indexing.get_collection(active).count() == 1


def test_queries_use_active_generation_and_never_staging(isolated_indexing, monkeypatch, tmp_path):
    from src.retrieval import retriever

    repository = tmp_path / "repo"
    repository.mkdir()
    (repository / "module.py").write_text("def live():\n    return 1\n", encoding="utf-8")
    monkeypatch.setattr(indexer, "get_embeddings", lambda texts: [[1.0, 2.0] for code in texts])
    indexer._run_indexing(str(repository), "repo")
    active_name = repository_indexes.get_active_collection_name("repo")
    active = isolated_indexing.get_collection(active_name)
    staging_name, staging = chroma_store.create_repository_generation("repo")
    staging.upsert(
        ids=["poison"], documents=["staging secret"], embeddings=[[1.0, 2.0]],
        metadatas=[{"repository": "repo", "file_path": "staged.py", "name": "poison"}],
    )
    monkeypatch.setattr(retriever, "get_embedding", lambda query: [1.0, 2.0])
    monkeypatch.setattr(retriever, "collection", None)
    monkeypatch.setattr(retriever, "_managed_collection", None)

    result = retriever.search("live", repository="repo", threshold=0)

    assert result["results"]
    assert active.queries == 1
    assert staging.queries == 0
    repository_indexes.discard_staging("repo", staging_name)
    chroma_store.cleanup_repository_generation(staging_name)


@pytest.mark.parametrize(
    "failure_stage",
    [
        "delete_repository_index_data",
        "delete_repository_state",
        "delete_repository_chunks",
        "delete_repository",
        "delete_repository_path",
        "clear_index_status",
        "complete_deletion",
    ],
)
def test_deletion_failure_is_recovered_on_startup_without_touching_other_repo(
    failure_stage,
    isolated_indexing,
    monkeypatch,
    tmp_path,
):
    import src.api.app as api_module
    from src.utils import index_status, repository_paths
    from src.utils import repository_lock

    repository_root = tmp_path / "repo"
    other_root = tmp_path / "other"
    repository_root.mkdir()
    other_root.mkdir()
    monkeypatch.setattr(repository_paths, "REPO_PATH_FILE", tmp_path / "paths.json")
    monkeypatch.setattr(repository_paths, "LOCK_FILE", tmp_path / "paths.lock")
    monkeypatch.setattr(index_status, "STATUS_FILE", tmp_path / "status.json")
    monkeypatch.setattr(index_status, "LOCK_FILE", tmp_path / "status.lock")
    monkeypatch.setattr(repository_lock, "LOCK_DIR", str(tmp_path / "locks"))
    monkeypatch.setattr(api_module, "delete_repository_chunks", lambda name: False)
    index_status.index_status.clear()
    index_status.index_status_records.clear()
    repositories.save_repository("repo")
    repositories.save_repository("other")
    repository_paths.REPO_PATH_FILE.write_text(
        json.dumps({
            "repo": str(repository_root.resolve()),
            "other": str(other_root.resolve()),
        }),
        encoding="utf-8",
    )

    for name in ("repo", "other"):
        generation, collection = chroma_store.create_repository_generation(name)
        collection.upsert(
            ids=[f"{name}-chunk"],
            documents=[f"{name} code"],
            embeddings=[[1.0, 0.0]],
            metadatas=[{
                "repository": name,
                "file_path": "src.py",
                "name": name,
                "start_line": 1,
                "end_line": 1,
            }],
        )
        chroma_store.commit_repository_generation(name, generation, 1)
        index_state.save_repository_state(name, {f"{name}/src.py": "hash"})

    repository_indexes.mark_deleting("repo")
    target = (
        repository_indexes.complete_deletion
        if failure_stage == "complete_deletion"
        else getattr(api_module, failure_stage)
    )
    did_fail = False

    def fail_once(*args, **kwargs):
        nonlocal did_fail
        if not did_fail:
            did_fail = True
            raise RuntimeError("injected deletion-stage failure")
        return target(*args, **kwargs)

    if failure_stage == "complete_deletion":
        monkeypatch.setattr(repository_indexes, "complete_deletion", fail_once)
    else:
        monkeypatch.setattr(api_module, failure_stage, fail_once)

    with pytest.raises(RuntimeError, match="injected deletion-stage failure"):
        api_module._finish_repository_deletion("repo")
    assert "repo" in repository_indexes.get_manifest_snapshot()["deleting"]

    if failure_stage == "complete_deletion":
        monkeypatch.setattr(repository_indexes, "complete_deletion", target)
    else:
        monkeypatch.setattr(api_module, failure_stage, target)

    # The durable marker remains after an injected stage failure. Calling the
    # same idempotent operation again simulates the restart retry path.
    api_module._finish_repository_deletion("repo")

    assert "repo" not in repository_indexes.get_manifest_snapshot()["deleting"]
    assert repositories.load_repositories() == ["other"]
    assert repository_paths.load_repository_paths() == {"other": str(other_root.resolve())}
    assert index_state.load_index_state() == {"other/src.py": "hash"}
    assert isolated_indexing.get_collection(
        repository_indexes.get_active_collection_name("other")
    ).count() == 1


def test_reindex_removes_chunks_for_deleted_function_and_file(
    isolated_indexing,
    monkeypatch,
    tmp_path,
):
    from src.retrieval import retriever

    repository = tmp_path / "repo"
    repository.mkdir()
    module = repository / "module.py"
    module.write_text(
        "def kept_function():\n    return 'keep'\n\n"
        "def removed_function():\n    return 'remove-me'\n",
        encoding="utf-8",
    )
    removed_file = repository / "removed_file.py"
    removed_file.write_text(
        "def removed_file_symbol():\n    return 'removed-file'\n",
        encoding="utf-8",
    )
    exports = []
    monkeypatch.setattr(
        indexer,
        "save_chunks",
        lambda chunks, path: exports.append(chunks),
    )
    monkeypatch.setattr(indexer, "get_embeddings", lambda texts: [[1.0, 2.0] for code in texts])
    indexer._run_indexing(str(repository), "repo")

    first_generation = repository_indexes.get_active_collection_name("repo")
    first_collection = isolated_indexing.get_collection(first_generation)
    first_data = first_collection.get()
    first_names = {metadata["name"] for metadata in first_data["metadatas"]}
    assert {"kept_function", "removed_function", "removed_file_symbol"} <= first_names

    module.write_text(
        "def kept_function():\n    return 'keep'\n",
        encoding="utf-8",
    )
    removed_file.unlink()

    indexer._run_indexing(str(repository), "repo")

    second_generation = repository_indexes.get_active_collection_name("repo")
    assert second_generation != first_generation
    assert first_generation not in isolated_indexing.collections
    active = isolated_indexing.get_collection(second_generation)
    active_data = active.get()
    active_names = [metadata["name"] for metadata in active_data["metadatas"]]
    active_documents = "\n".join(active_data["documents"])
    assert active_names == ["kept_function"]
    assert all(
        metadata["file_path"] == "module.py"
        for metadata in active_data["metadatas"]
    )
    assert "removed_function" not in active_documents
    assert "removed_file_symbol" not in active_documents
    assert "removed_file.py" not in json.dumps(active_data["metadatas"])
    stale_documents = set(first_data["documents"]) - set(active_data["documents"])
    assert stale_documents
    assert exports[-1] == [
        {
            "code": "def kept_function():\n    return 'keep'",
            "name": "kept_function",
            "start_line": 1,
            "end_line": 2,
            "parameters": "",
            "type": "FunctionDef",
            "repository": "repo",
            "file_path": "module.py",
            "parent_class": "None",
            "return_type": "None",
        }
    ]
    assert not stale_documents & {item["code"] for item in exports[-1]}
    assert index_state.load_repository_state("repo", repository) == {
        "repo/module.py": file_hash.get_hash_file(module)
    }

    monkeypatch.setattr(retriever, "get_embedding", lambda query: [1.0, 2.0])
    monkeypatch.setattr(retriever, "collection", None)
    monkeypatch.setattr(retriever, "_managed_collection", None)
    for query in (
        "Where is removed_function defined?",
        "removed_file.py removed_file_symbol",
    ):
        results = retriever.search(
            query,
            repository="repo",
            k=10,
            threshold=0,
        )["results"]
        assert results
        for item in results:
            assert item["metadata"]["name"] != "removed_function"
            assert item["metadata"]["name"] != "removed_file_symbol"
            assert item["metadata"]["file_path"] != "removed_file.py"
            assert "removed_function" not in item["code"]
            assert "removed_file_symbol" not in item["code"]
        assert not stale_documents & {item["code"] for item in results}


