from src.ingestion.paths import resolve_file_within_repository


def read_python_file(file_path, repository_root):
    """Read a Python source file after independently checking containment."""
    safe_path = resolve_file_within_repository(file_path, repository_root)
    return safe_path.read_text(encoding="utf-8")
