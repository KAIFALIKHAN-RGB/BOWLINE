from pathlib import Path
from src.ingestion.import_control import check_import_cancelled

from src.ingestion.paths import resolve_file_within_repository, resolve_repository_root


def load_python_file(folder_path):
    """List Python source files contained by the canonical repository root."""
    requested_root = Path(folder_path).expanduser()
    root = resolve_repository_root(folder_path)
    python_files = []
    ignored_dirs = {".venv", "venv", "__pycache__", ".git", "tests"}

    for file in root.rglob("*.py"):
        check_import_cancelled()
        relative_parts = file.relative_to(root).parts
        if any(part in ignored_dirs for part in relative_parts[:-1]):
            continue

        canonical_file = resolve_file_within_repository(file, root)
        python_files.append(requested_root / canonical_file.relative_to(root))

    return python_files
