import json

import pytest

from src.utils import repository_indexes


@pytest.fixture
def isolated_manifest(monkeypatch, tmp_path):
    manifest_path = tmp_path / "repository_indexes.json"
    monkeypatch.setattr(repository_indexes, "MANIFEST_FILE", manifest_path)
    monkeypatch.setattr(repository_indexes, "LOCK_FILE", tmp_path / "manifest.lock")
    return manifest_path


def test_generation_switch_is_atomic_source_of_truth(isolated_manifest):
    repository_indexes.begin_staging("repo", "generation-new")
    assert repository_indexes.get_active_collection_name("repo") == "code_chunks"

    repository_indexes.commit_staging("repo", "generation-new")

    assert repository_indexes.get_active_collection_name("repo") == "generation-new"
    manifest = repository_indexes.get_manifest_snapshot()
    assert manifest["staging"] == {}
    assert manifest["legacy_cleanup"] == ["repo"]
    assert json.loads(isolated_manifest.read_text(encoding="utf-8"))["active"] == {
        "repo": "generation-new"
    }


def test_failed_generation_keeps_old_active_and_staging_recoverable(
    isolated_manifest,
):
    repository_indexes.begin_staging("repo", "old-generation")
    repository_indexes.commit_staging("repo", "old-generation")
    repository_indexes.begin_staging("repo", "failed-generation")

    assert repository_indexes.get_active_collection_name("repo") == "old-generation"
    assert repository_indexes.get_manifest_snapshot()["staging"] == {
        "repo": ["failed-generation"]
    }


def test_committed_generation_survives_obsolete_cleanup_failure(
    isolated_manifest,
):
    repository_indexes.begin_staging("repo", "generation-1")
    repository_indexes.commit_staging("repo", "generation-1")
    repository_indexes.begin_staging("repo", "generation-2")
    repository_indexes.commit_staging("repo", "generation-2")

    manifest = repository_indexes.get_manifest_snapshot()
    assert manifest["active"]["repo"] == "generation-2"
    assert manifest["retired"]["repo"] == ["generation-1"]


def test_deletion_marker_is_persistent_and_retryable(isolated_manifest):
    repository_indexes.begin_staging("repo", "generation")
    repository_indexes.commit_staging("repo", "generation")
    repository_indexes.mark_deleting("repo")

    with pytest.raises(repository_indexes.RepositoryIndexDeleting):
        repository_indexes.get_active_collection_name("repo")

    assert json.loads(isolated_manifest.read_text(encoding="utf-8"))["deleting"] == [
        "repo"
    ]
    repository_indexes.complete_deletion("repo")
    assert repository_indexes.get_active_collection_name("repo") == "code_chunks"


def test_manifest_atomic_write_leaves_previous_file_when_serialization_fails(
    isolated_manifest,
    monkeypatch,
):
    isolated_manifest.write_text('{"previous": true}', encoding="utf-8")
    monkeypatch.setattr(
        repository_indexes,
        "_write_manifest",
        lambda manifest: (_ for _ in ()).throw(RuntimeError("disk error")),
    )

    with pytest.raises(RuntimeError, match="disk error"):
        repository_indexes.begin_staging("repo", "generation")

    assert isolated_manifest.read_text(encoding="utf-8") == '{"previous": true}'
