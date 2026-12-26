from pathlib import Path


def resolve_repository_root(repository_root):
    """Resolve and validate an existing repository directory."""
    root = Path(repository_root).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Repository root must be an existing directory.")
    return root


def resolve_file_within_repository(file_path, repository_root):
    """Resolve a source file and reject paths that escape its repository."""
    root = resolve_repository_root(repository_root)
    candidate = Path(file_path).expanduser().resolve(strict=True)

    try:
        candidate.relative_to(root)
    except ValueError as error:
        raise ValueError("Source file resolves outside the repository root.") from error

    if not candidate.is_file():
        raise ValueError("Source path must be a file.")
    return candidate
