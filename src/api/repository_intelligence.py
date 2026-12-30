"""Read-only repository inspection endpoints for the code intelligence layers.

These routes expose only data the indexer and import graph can establish:
indexed Python files, their source text, and file-level import edges. They do
not read arbitrary directories or accept absolute paths.
"""

from pathlib import Path, PurePosixPath, PureWindowsPath

from fastapi import APIRouter, HTTPException, Query

from src.ingestion.loader import load_python_file, PASSAGE_LANGUAGES
from src.ingestion import github_import
from src.utils.index_state import load_repository_state
from src.relationships.import_graph import build_import_graph
from src.storage.chroma_store import get_repository_chunk_metadata
from src.utils.repositories import load_repositories
from src.utils.repository_paths import get_repository_path


MAX_FILE_BYTES = 512_000
MAX_GRAPH_NODES = 400
MAX_REPOSITORY_SUGGESTIONS = 6

router = APIRouter(prefix="/repositories", tags=["repository intelligence"])


def _repository_root(repository: str) -> Path:
    """Resolve the registered source root for an indexed repository."""

    if repository not in load_repositories():
        raise HTTPException(
            status_code=404,
            detail=f"Repository '{repository}' is not indexed.",
        )

    registered_path = get_repository_path(repository)
    if not registered_path:
        raise HTTPException(
            status_code=404,
            detail=f"Repository '{repository}' has no registered source path.",
        )

    root = Path(registered_path).resolve()
    if not root.is_dir():
        raise HTTPException(
            status_code=404,
            detail=f"Repository '{repository}' source path is unavailable.",
        )
    return root


def _indexed_passages(root):
    if root.parent != github_import.MANAGED_DIR.resolve():
        return set()
    prefix = root.name + "/"
    return {key[len(prefix):] for key in load_repository_state(root.name, root)
            if key.startswith(prefix) and Path(key).suffix.lower() in PASSAGE_LANGUAGES}


def _resolve_relative_file(root: Path, file_path: str) -> Path:
    """Resolve one repository-relative Python file without escaping the root."""

    candidate = Path(file_path)
    posix_candidate = PurePosixPath(file_path)
    windows_candidate = PureWindowsPath(file_path)
    if (
        candidate.is_absolute()
        or posix_candidate.is_absolute()
        or windows_candidate.is_absolute()
        or windows_candidate.drive
        or any(
            part == ".."
            for parsed_path in (candidate, posix_candidate, windows_candidate)
            for part in parsed_path.parts
        )
    ):
        raise HTTPException(
            status_code=400,
            detail="path must be a repository-relative file path.",
        )

    try:
        resolved = (root / candidate).resolve(strict=True)
    except (OSError, RuntimeError):
        raise HTTPException(status_code=404, detail="File not found.") from None

    try:
        resolved.relative_to(root)
    except ValueError:
        raise HTTPException(
            status_code=403,
            detail="File must remain inside the repository.",
        ) from None

    if not resolved.is_file():
        raise HTTPException(status_code=400, detail="path must identify a file.")
    if resolved.suffix.lower() != ".py" and resolved.relative_to(root).as_posix() not in _indexed_passages(root):
        raise HTTPException(
            status_code=400,
            detail="Only Python source files can be inspected.",
        )
    return resolved


@router.get("/{repository}/files")
def list_repository_files(repository: str):
    """Return the indexed Python files that can appear in a citation."""

    root = _repository_root(repository)
    files = _indexed_passages(root)

    for file_path in load_python_file(root):
        try:
            files.add(file_path.resolve(strict=True).relative_to(root).as_posix())
        except (OSError, RuntimeError, ValueError):
            continue

    return {"repository": repository, "files": sorted(files)}


@router.get("/{repository}/file")
def read_repository_file(
    repository: str,
    path: str = Query(..., min_length=1, max_length=600),
):
    """Return one UTF-8 Python source file from a registered repository."""

    root = _repository_root(repository)
    resolved = _resolve_relative_file(root, path)

    try:
        size_bytes = resolved.stat().st_size
    except OSError:
        raise HTTPException(status_code=404, detail="File not found.") from None

    if size_bytes > MAX_FILE_BYTES:
        raise HTTPException(
            status_code=413,
            detail="File is too large to inspect.",
        )

    try:
        content = resolved.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        raise HTTPException(
            status_code=415,
            detail="File is not readable UTF-8 text.",
        ) from None

    return {
        "repository": repository,
        "path": resolved.relative_to(root).as_posix(),
        "language": PASSAGE_LANGUAGES.get(resolved.suffix.lower(), "python"),
        "line_count": len(content.splitlines()),
        "size_bytes": size_bytes,
        "content": content,
    }


@router.get("/{repository}/graph")
def repository_import_graph(repository: str):
    """Return the repository-local, file-level import graph."""

    root = _repository_root(repository)
    graph = build_import_graph(root)

    all_nodes = sorted(graph.nodes)
    truncated = len(all_nodes) > MAX_GRAPH_NODES
    nodes = all_nodes[:MAX_GRAPH_NODES]
    included = set(nodes)

    edges = []
    for source in nodes:
        for target in sorted(graph.edges.get(source, set())):
            if target in included:
                edges.append({"source": source, "target": target})

    unresolved_imports = sum(len(targets) for targets in graph.unresolved.values())

    return {
        "repository": repository,
        "nodes": nodes,
        "edges": edges,
        "total_nodes": len(all_nodes),
        "truncated": truncated,
        "unresolved_imports": unresolved_imports,
    }


@router.get("/{repository}/suggestions")
def repository_symbol_suggestions(repository: str):
    """Return prompts grounded in symbols stored in this active index."""
    if repository not in load_repositories():
        raise HTTPException(
            status_code=404,
            detail=f"Repository '{repository}' is not indexed.",
        )

    try:
        metadata_rows = get_repository_chunk_metadata(repository, limit=500)
    except Exception:
        raise HTTPException(
            status_code=503,
            detail="Repository index is temporarily unavailable.",
        ) from None

    symbols = {
        (metadata.get("name", "").strip(), metadata.get("file_path", "").strip())
        for metadata in metadata_rows
        if metadata.get("repository") == repository
        if isinstance(metadata.get("name"), str)
        and metadata.get("name", "").strip()
        and isinstance(metadata.get("file_path"), str)
        and metadata.get("file_path", "").strip()
        and metadata.get("name", "").strip().lower() not in {"module", "<module>"}
    }
    suggestions = [
        {
            "symbol": symbol,
            "file_path": file_path,
            "prompt": f"Where is {symbol} implemented?",
        }
        for symbol, file_path in sorted(symbols)[:MAX_REPOSITORY_SUGGESTIONS]
    ]
    return {"repository": repository, "suggestions": suggestions}
