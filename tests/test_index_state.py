from pathlib import Path

import pytest

from src.utils import index_state


def test_load_repository_state_normalizes_legacy_absolute_and_relative_keys(
    monkeypatch,
    tmp_path,
):
    root = tmp_path / "repo-a"
    root.mkdir()
    source = root / "src" / "module.py"
    source.parent.mkdir()
    source.write_text("value = 1", encoding="utf-8")
    monkeypatch.setattr(index_state, "STATE_FILE", tmp_path / "hashes.json")
    monkeypatch.setattr(index_state, "LOCK_FILE", tmp_path / "hashes.lock")
    index_state.save_index_state(
        {
            str(source): "old-absolute",
            "repo-a\\src\\module.py": "old-relative",
            "repo-b/src/module.py": "other-repo",
        }
    )

    state = index_state.load_repository_state("repo-a", root)

    assert state == {"repo-a/src/module.py": "old-relative"}


def test_save_and_delete_repository_state_preserve_unrelated_hashes(
    monkeypatch,
    tmp_path,
):
    root = tmp_path / "repo-a"
    root.mkdir()
    legacy_source = root / "legacy.py"
    legacy_source.write_text("pass", encoding="utf-8")
    monkeypatch.setattr(index_state, "STATE_FILE", tmp_path / "hashes.json")
    monkeypatch.setattr(index_state, "LOCK_FILE", tmp_path / "hashes.lock")
    index_state.save_index_state(
        {
            str(legacy_source): "legacy",
            "repo-a/old.py": "old",
            "repo-b/new.py": "unrelated",
        }
    )

    index_state.save_repository_state(
        "repo-a",
        {"repo-a/current.py": "current"},
        root,
    )
    assert index_state.load_index_state() == {
        "repo-b/new.py": "unrelated",
        "repo-a/current.py": "current",
    }

    index_state.delete_repository_state("repo-a", root)
    assert index_state.load_index_state() == {"repo-b/new.py": "unrelated"}


def test_legacy_absolute_hash_for_another_repository_is_not_removed(
    monkeypatch,
    tmp_path,
):
    root_a = tmp_path / "repo-a"
    root_b = tmp_path / "repo-b"
    root_a.mkdir()
    root_b.mkdir()
    source_b = root_b / "module.py"
    source_b.write_text("pass", encoding="utf-8")
    monkeypatch.setattr(index_state, "STATE_FILE", tmp_path / "hashes.json")
    monkeypatch.setattr(index_state, "LOCK_FILE", tmp_path / "hashes.lock")
    index_state.save_index_state({str(source_b): "repo-b"})

    index_state.delete_repository_state("repo-a", root_a)

    assert index_state.load_index_state() == {str(source_b): "repo-b"}


def test_canonical_relative_hash_takes_precedence_over_legacy_duplicate(
    monkeypatch,
    tmp_path,
):
    root = tmp_path / "repo"
    root.mkdir()
    source = root / "module.py"
    source.write_text("pass", encoding="utf-8")
    monkeypatch.setattr(index_state, "STATE_FILE", tmp_path / "hashes.json")
    monkeypatch.setattr(index_state, "LOCK_FILE", tmp_path / "hashes.lock")
    index_state.save_index_state(
        {
            str(source): "legacy",
            "repo/module.py": "canonical",
        }
    )

    assert index_state.load_repository_state("repo", root) == {
        "repo/module.py": "canonical"
    }


def test_delete_without_root_refuses_ambiguous_legacy_absolute_hashes(
    monkeypatch,
    tmp_path,
):
    root = tmp_path / "repo"
    root.mkdir()
    source = root / "module.py"
    source.write_text("pass", encoding="utf-8")
    state_file = tmp_path / "hashes.json"
    monkeypatch.setattr(index_state, "STATE_FILE", state_file)
    monkeypatch.setattr(index_state, "LOCK_FILE", tmp_path / "hashes.lock")
    index_state.save_index_state({str(source): "legacy"})

    with pytest.raises(ValueError, match="repository root"):
        index_state.delete_repository_state("repo")

    assert index_state.load_index_state() == {str(source): "legacy"}
