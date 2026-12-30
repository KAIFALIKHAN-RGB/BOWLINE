from src.ingestion.loader import load_python_file, passage_files
from src.ingestion import github_import
from src.ingestion.import_control import ImportCancelled, begin_import_commit, check_import_cancelled
from src.ingestion.reader import read_python_file
from src.ingestion.paths import resolve_repository_root
from src.parser.ast_parser import parse_code
from src.chunking.chunker import extract_chunks, passage_chunks
from src.utils.storage import repository_chunks_path, save_chunks
from src.storage.chroma_store import (
    create_repository_generation,
    get_repository_chunks,
    commit_repository_generation,
    cleanup_retired_generations,
    cleanup_repository_generation,
    generation_chunk_id,
)
from src.embeddings.embedder import get_embeddings
from src.utils.file_hash import get_hash_file
from src.utils.index_state import (load_repository_state, save_repository_state)
from src.utils.index_status import report_progress, set_index_status
from src.utils.repositories import save_repository
from src.utils.repository_paths import save_repository_path
from src.utils.repository_lock import get_repository_lock
from src.storage.storage_lock import storage_access
import logging
from time import perf_counter
import os
from pathlib import Path


logger = logging.getLogger(__name__)
EMBEDDING_BATCH_SIZE = 8


def _embedded_chunks(name, chunks):
    total = len(chunks)
    report_progress(name, "embedding", 0, total)
    for start in range(0, total, EMBEDDING_BATCH_SIZE):
        check_import_cancelled()
        batch = chunks[start:start + EMBEDDING_BATCH_SIZE]
        vectors = get_embeddings([chunk["code"] for chunk in batch])
        check_import_cancelled()
        yield from zip(batch, vectors, strict=True)
        report_progress(name, "embedding", start + len(batch), total)


def _index_codebase(repo_path):
    repository_name = os.path.basename(os.path.normpath(repo_path))
    with get_repository_lock(repository_name):
        return _run_indexing(repo_path, repository_name)

def _run_indexing(repo_path, repository_name):
    started = perf_counter()
    report_progress(repository_name, "scanning")
    repository_root = resolve_repository_root(repo_path)
    save_repository_path(repository_name, str(repository_root))
    files = load_python_file(repo_path)
    managed = repository_root.parent == github_import.MANAGED_DIR.resolve()
    if managed:
        files.extend(passage_files(repository_root))
    check_import_cancelled()
    old_state = load_repository_state(repository_name, repository_root)
    new_state = {}
    staged_chunks = []
    changed_chunks = []
    unchanged_relative_paths = set()

    new_files_count = 0
    modified_files_count = 0
    unchanged_files_count = 0
    deleted_files_count = 0

    old_chunks = get_repository_chunks(repository_name)
    previous_documents = old_chunks.get("documents") or []
    previous_metadatas = old_chunks.get("metadatas") or []
    previous_embeddings = old_chunks.get("embeddings")
    reusable_by_path = {}
    for index, metadata in enumerate(previous_metadatas):
        if not isinstance(metadata, dict):
            continue
        old_path = metadata.get("file_path")
        if not old_path:
            continue
        try:
            candidate = Path(old_path)
            if not candidate.is_absolute():
                parts = candidate.parts
                if len(parts) > 1 and parts[0].casefold() == repository_name.casefold():
                    candidate = Path(*parts[1:])
                candidate = repository_root / candidate
            relative_path = candidate.resolve(strict=False).relative_to(
                repository_root
            ).as_posix()
        except (OSError, RuntimeError, ValueError):
            continue
        embedding = previous_embeddings[index] if previous_embeddings is not None else None
        reusable_by_path.setdefault(relative_path, []).append(
            (previous_documents[index], metadata, embedding)
        )

    for i, file in enumerate(files):
        report_progress(repository_name, "parsing", i, len(files))
        check_import_cancelled()
        file = Path(file).resolve(strict=True)
        relative_path = file.relative_to(repository_root).as_posix()
        file_key = f"{repository_name}/{relative_path}"
        current_hash = get_hash_file(file)

        new_state[file_key] = current_hash

        if old_state.get(file_key) == current_hash:
            unchanged_files_count += 1
            unchanged_relative_paths.add(relative_path)
            logger.debug("Skipping unchanged file: %s", file)
            continue

        if file_key in old_state or f"{repository_name}\\{relative_path}" in old_state:
            modified_files_count += 1
            logger.debug("File modified; removing old chunks: %s", file)
        else:
            new_files_count += 1

        logger.debug("Reading: %s", file)

        if managed and file.suffix.lower() != ".py":
            try:
                text = read_python_file(file, repository_root)
            except UnicodeDecodeError:
                continue
            changed_chunks.extend(passage_chunks(text, relative_path))
            continue
        code = read_python_file(file, repository_root)
        tree = parse_code(code)
        if tree is None:
            logger.warning(
                "Skipping file with invalid Python syntax: %s", relative_path
            )
            continue
        chunks = extract_chunks(
            tree,
            code,
            relative_path,
            repository_name
            )
        if managed and not chunks:
            chunks = passage_chunks(code, relative_path)
        changed_chunks.extend(chunks)

    deleted_files = set(old_state.keys()) - set(new_state.keys())

    for deleted_file in deleted_files:
        deleted_files_count += 1
        logger.debug("File deleted; removing old chunks: %s", deleted_file)
        try:
            relative = Path(deleted_file).resolve(strict=False).relative_to(
                repository_root
            ).as_posix()
        except (OSError, RuntimeError, ValueError):
            relative = deleted_file
        reusable_by_path.pop(relative, None)

    for relative_path in unchanged_relative_paths:
        check_import_cancelled()
        for document, metadata, embedding in reusable_by_path.get(relative_path, []):
            if embedding is None:
                # Old collections without stored embeddings need re-embedding.
                changed_chunks.append({
                    "code": document,
                    **metadata,
                    "parameters": (metadata.get("parameters") or "").split(",")
                    if metadata.get("parameters") else [],
                })
            else:
                copied_metadata = dict(metadata)
                copied_metadata["repository"] = repository_name
                copied_metadata["file_path"] = relative_path
                staged_chunks.append({
                    "code": document,
                    "metadata": copied_metadata,
                    "embedding": embedding,
                })

    parsed = perf_counter()
    for chunk, embedding in _embedded_chunks(repository_name, changed_chunks):
        staged_chunks.append({
            "code": chunk["code"],
            "metadata": {
                "name": chunk["name"],
                "start_line": chunk["start_line"],
                "end_line": chunk["end_line"],
                "parameters": ",".join(chunk["parameters"])
                if chunk["parameters"] else "",
                "type": chunk["type"],
                "repository": repository_name,
                "file_path": chunk["file_path"],
                "parent_class": str(chunk["parent_class"]),
                "return_type": str(chunk["return_type"]),
            },
            "embedding": embedding,
        })

    check_import_cancelled()
    embedded = perf_counter()
    report_progress(repository_name, "storing", 0, len(staged_chunks))
    stage_name = None
    try:
        stage_name, stage_collection = create_repository_generation(repository_name)
        with storage_access():
            for offset in range(0, len(staged_chunks), 128):
                check_import_cancelled()
                batch = staged_chunks[offset:offset + 128]
                # Existing vectors are copied verbatim; changed files alone are embedded.
                stage_collection.upsert(
                    ids=[
                        generation_chunk_id(
                            item["metadata"]["file_path"],
                            item["metadata"]["start_line"],
                            item["metadata"]["end_line"],
                            item["metadata"]["type"],
                            item["metadata"]["name"],
                        )
                        for item in batch
                    ],
                    documents=[item["code"] for item in batch],
                    embeddings=[
                        item["embedding"].tolist()
                        if hasattr(item["embedding"], "tolist")
                        else item["embedding"]
                        for item in batch
                    ],
                    metadatas=[item["metadata"] for item in batch],
                )
                report_progress(repository_name, "storing", offset + len(batch), len(staged_chunks))
        report_progress(repository_name, "finalizing")
        begin_import_commit()
        commit_repository_generation(repository_name, stage_name, len(staged_chunks))
        stage_name = None
    finally:
        if stage_name is not None:
            try:
                cleanup_repository_generation(stage_name)
                from src.utils import repository_indexes
                repository_indexes.discard_staging(repository_name, stage_name)
            except Exception:
                logger.exception("Could not clean failed staging generation %s", stage_name)

    all_chunks = [
        {"code": item["code"], **item["metadata"]}
        for item in staged_chunks
    ]
    save_chunks(all_chunks, repository_chunks_path(repository_name))
    save_repository_state(repository_name, new_state, repository_root)
    save_repository(repository_name)
    try:
        cleanup_retired_generations(repository_name)
    except Exception:
        logger.exception("Active index committed; old generation cleanup deferred.")

    timing_logger = logger if logger.isEnabledFor(logging.INFO) else logging.getLogger("uvicorn.error")
    timing_logger.info(
        "Indexing summary for %s: new=%s modified=%s unchanged=%s "
        "deleted=%s chunks=%s scan_parse=%.2fs embedding=%.2fs storage=%.2fs",
        repository_name,
        new_files_count,
        modified_files_count,
        unchanged_files_count,
        deleted_files_count,
        len(staged_chunks),
        parsed - started, embedded - parsed, perf_counter() - embedded,
    )

def index_codebase(repo_path, *, acquire_lock=True):
        repository_name = os.path.basename(os.path.normpath(repo_path))

        set_index_status(repository_name, "indexing")

        try:
            if acquire_lock:
                _index_codebase(repo_path)
            else:
                _run_indexing(repo_path, repository_name)
            set_index_status(repository_name, "completed")

        except ImportCancelled:
            # The import worker publishes the terminal state after cleanup.
            raise
        except Exception:
            set_index_status(repository_name, "failed")
            logger.exception("Indexing failed for repository %s.", repository_name)
            raise
