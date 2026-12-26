import pytest
from pathlib import Path

from src.ingestion.loader import load_python_file
from src.ingestion.reader import read_python_file


def test_loader_returns_only_files_under_canonical_repository_root(tmp_path):
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "src" / "app.py").write_text("answer = 42\n", encoding="utf-8")
    (tmp_path / "outside.py").write_text("secret = True\n", encoding="utf-8")

    files = load_python_file(root)

    assert files == [(root / "src" / "app.py").resolve()]


def test_reader_rejects_path_traversal_before_opening(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    outside = tmp_path / "outside.py"
    outside.write_text("secret = True\n", encoding="utf-8")

    with pytest.raises(ValueError, match="outside the repository root"):
        read_python_file(root / ".." / outside.name, root)


def test_reader_rejects_symlink_escape(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    outside = tmp_path / "outside.py"
    outside.write_text("secret = True\n", encoding="utf-8")
    link = root / "linked.py"

    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("This Windows environment does not permit file symlinks.")

    with pytest.raises(ValueError, match="outside the repository root"):
        read_python_file(link, root)


def test_loader_rejects_symlinked_python_file_that_escapes_root(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    outside = tmp_path / "outside.py"
    outside.write_text("secret = True\n", encoding="utf-8")
    link = root / "linked.py"

    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("This Windows environment does not permit file symlinks.")

    with pytest.raises(ValueError, match="outside the repository root"):
        load_python_file(root)


def test_reader_rejects_a_symlink_target_that_resolves_outside_root(
    monkeypatch,
    tmp_path,
):
    root = tmp_path / "repo"
    root.mkdir()
    link = root / "linked.py"
    outside = tmp_path / "outside.py"
    outside.write_text("secret = True\n", encoding="utf-8")
    original_resolve = Path.resolve

    def resolve_with_external_target(path, *, strict=False):
        if path == link:
            return outside
        return original_resolve(path, strict=strict)

    monkeypatch.setattr(Path, "resolve", resolve_with_external_target)

    with pytest.raises(ValueError, match="outside the repository root"):
        read_python_file(link, root)


def test_loader_rejects_a_symlink_target_that_resolves_outside_root(
    monkeypatch,
    tmp_path,
):
    root = tmp_path / "repo"
    root.mkdir()
    link = root / "linked.py"
    link.touch()
    outside = tmp_path / "outside.py"
    outside.write_text("secret = True\n", encoding="utf-8")
    original_resolve = Path.resolve

    def resolve_with_external_target(path, *, strict=False):
        if path == link:
            return outside
        return original_resolve(path, strict=strict)

    monkeypatch.setattr(Path, "resolve", resolve_with_external_target)

    with pytest.raises(ValueError, match="outside the repository root"):
        load_python_file(root)
