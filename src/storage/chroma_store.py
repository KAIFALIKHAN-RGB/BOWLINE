import chromadb 
import shutil
import os
import hashlib
import logging
import uuid
from src.storage.storage_lock import storage_access
from src.utils import repository_indexes

client = None
collection = None
_storage_generation = 0
_reset_callbacks = []
logger = logging.getLogger(__name__)


def get_collection():
    with storage_access():
        return get_collection_unlocked()


def get_collection_unlocked():
    global client, collection

    if collection is None:
        client = get_client_unlocked()

        collection = client.get_or_create_collection(
            name="code_chunks",
            metadata={"hnsw:space": "cosine"}
        )

    return collection


def get_client():
    """Return the persistent Chroma client without opening a collection."""
    with storage_access():
        return get_client_unlocked()


def get_client_unlocked():
    global client

    if client is None:
        client = chromadb.PersistentClient(path="data/chroma_db")
    return client


def check_connection():
    """Check Chroma connectivity without requiring or creating a collection."""
    with storage_access():
        get_client_unlocked().heartbeat()
    return True


def get_existing_collection_unlocked():
    """Return the persisted collection without creating it when absent."""
    global client, collection

    if collection is not None:
        return collection

    collection = get_client_unlocked().get_collection(name="code_chunks")
    return collection


def get_repository_collection_unlocked(repository):
    """Resolve only the committed generation for a repository."""
    collection_name = repository_indexes.get_active_collection_name(repository)
    if collection_name == repository_indexes.LEGACY_COLLECTION:
        return get_existing_collection_unlocked()
    return get_client_unlocked().get_collection(name=collection_name)


def _repository_has_collection_unlocked(repository):
    manifest = repository_indexes.get_manifest_snapshot()
    collection_name = manifest["active"].get(
        repository, repository_indexes.LEGACY_COLLECTION
    )
    if (
        collection_name == repository_indexes.LEGACY_COLLECTION
        and collection is not None
    ):
        return True
    return collection_name in _collection_names_unlocked(get_client_unlocked())


def create_repository_generation(repository):
    """Register and create an isolated collection hidden from normal queries."""
    repository_key = hashlib.sha256(repository.encode("utf-8")).hexdigest()[:12]
    collection_name = f"idx_{repository_key}_{uuid.uuid4().hex[:12]}"
    repository_indexes.begin_staging(repository, collection_name)
    try:
        with storage_access():
            staged = get_client_unlocked().create_collection(
                name=collection_name,
                metadata={
                    "hnsw:space": "cosine",
                    "repository": repository,
                    "generation": collection_name.rsplit("_", 1)[-1],
                },
            )
        return collection_name, staged
    except Exception:
        # Leave the manifest entry for startup cleanup if collection creation
        # partially succeeded before the storage layer raised.
        raise


def _collection_names_unlocked(active_client):
    names = set()
    for item in active_client.list_collections():
        names.add(item if isinstance(item, str) else item.name)
    return names


def _delete_collection_if_exists_unlocked(collection_name):
    active_client = get_client_unlocked()
    if collection_name in _collection_names_unlocked(active_client):
        active_client.delete_collection(name=collection_name)


def upsert_chunks_into_collection(collection, chunks, embeddings, batch_size=128):
    """Write a full generation in bounded batches to its private collection."""
    if len(chunks) != len(embeddings):
        raise ValueError("Chunk and embedding counts must match.")

    for offset in range(0, len(chunks), batch_size):
        chunk_batch = chunks[offset:offset + batch_size]
        embedding_batch = embeddings[offset:offset + batch_size]
        with storage_access():
            collection.upsert(
                ids=[
                    generation_chunk_id(
                        chunk["file_path"],
                        chunk["start_line"],
                        chunk["end_line"],
                        chunk["type"],
                        chunk["name"],
                    )
                    for chunk in chunk_batch
                ],
                documents=[chunk["code"] for chunk in chunk_batch],
                embeddings=[
                    embedding.tolist() if hasattr(embedding, "tolist") else embedding
                    for embedding in embedding_batch
                ],
                metadatas=[_chunk_metadata(chunk) for chunk in chunk_batch],
            )


def generation_chunk_id(file_path, start_line, end_line, symbol_type, name):
    identity = hashlib.sha256(
        f"{symbol_type}\0{name}".encode("utf-8")
    ).hexdigest()[:12]
    return f"{file_path}:{start_line}:{end_line}:{identity}"


def _chunk_metadata(chunk):
    return {
        "name": chunk["name"],
        "start_line": chunk["start_line"],
        "end_line": chunk["end_line"],
        "parameters": ",".join(chunk["parameters"]) if chunk["parameters"] else "",
        "type": chunk["type"],
        "repository": chunk["repository"],
        "file_path": chunk["file_path"],
        "parent_class": str(chunk["parent_class"]),
        "return_type": str(chunk["return_type"]),
    }


def get_repository_chunks(repository):
    with storage_access():
        manifest = repository_indexes.get_manifest_snapshot()
        if repository not in manifest["active"]:
            # Legacy repositories share code_chunks; first-time indexes may not
            # have created it yet. Do not create it just to read old chunks.
            if repository_indexes.LEGACY_COLLECTION not in _collection_names_unlocked(
                get_client_unlocked()
            ):
                return {"ids": [], "documents": [], "metadatas": [], "embeddings": []}
        active_collection = get_repository_collection_unlocked(repository)
        result = active_collection.get(
            where={"repository": repository},
            include=["documents", "metadatas", "embeddings"],
        )
    return result


def commit_repository_generation(repository, collection_name, expected_chunks):
    with storage_access():
        staged = get_client_unlocked().get_collection(name=collection_name)
        stored = staged.get(
            where={"repository": repository},
            include=["metadatas"],
        )
        ids = stored.get("ids") or []
        metadatas = stored.get("metadatas") or []
        if len(ids) != expected_chunks or len(metadatas) != expected_chunks:
            raise RuntimeError("Staged repository generation failed verification.")
        if any(
            not isinstance(metadata, dict)
            or metadata.get("repository") != repository
            for metadata in metadatas
        ):
            raise RuntimeError("Staged repository generation failed verification.")
    repository_indexes.commit_staging(repository, collection_name)


def cleanup_repository_generation(collection_name):
    with storage_access():
        _delete_collection_if_exists_unlocked(collection_name)


def cleanup_retired_generations(repository):
    manifest = repository_indexes.get_manifest_snapshot()
    for collection_name in list(manifest["retired"].get(repository, [])):
        cleanup_repository_generation(collection_name)
        repository_indexes.finish_retired_collection(repository, collection_name)

    if repository in manifest["legacy_cleanup"]:
        with storage_access():
            if repository_indexes.LEGACY_COLLECTION in _collection_names_unlocked(
                get_client_unlocked()
            ):
                legacy = get_existing_collection_unlocked()
                legacy.delete(where={"repository": repository})
        repository_indexes.finish_legacy_cleanup(repository)


def recover_repository_generations():
    """Discard abandoned staging generations and retry old-generation cleanup."""
    manifest = repository_indexes.get_manifest_snapshot()
    for repository, names in manifest["staging"].items():
        if repository in manifest["deleting"]:
            continue
        for collection_name in list(names):
            cleanup_repository_generation(collection_name)
            repository_indexes.discard_staging(repository, collection_name)
    for repository in set(manifest["retired"]) | set(manifest["legacy_cleanup"]):
        if repository not in manifest["deleting"]:
            cleanup_retired_generations(repository)


def delete_repository_index_data(repository):
    """Delete only generations owned by one repository; safe to retry."""
    manifest = repository_indexes.get_manifest_snapshot()
    names = set(manifest["staging"].get(repository, []))
    names.update(manifest["retired"].get(repository, []))
    active_name = manifest["active"].get(repository)
    if active_name and active_name != repository_indexes.LEGACY_COLLECTION:
        names.add(active_name)

    with storage_access():
        active_client = get_client_unlocked()
        existing = _collection_names_unlocked(active_client)
        legacy_needed = (
            active_name is None
            or active_name == repository_indexes.LEGACY_COLLECTION
            or repository in manifest["legacy_cleanup"]
        )
        if legacy_needed and repository_indexes.LEGACY_COLLECTION in existing:
            active_client.get_collection(
                name=repository_indexes.LEGACY_COLLECTION
            ).delete(where={"repository": repository})
        for collection_name in sorted(names):
            if collection_name in existing:
                active_client.delete_collection(name=collection_name)


def get_repository_chunk_count(repository):
    """Return total chunk count for a repository in ChromaDB."""
    with storage_access():
        if not _repository_has_collection_unlocked(repository):
            return 0
        active_collection = get_repository_collection_unlocked(repository)
        result = active_collection.get(
            where={"repository": repository},
            include=[],
        )
    return len(result.get("ids", []))


def get_repository_file_count(repository):
    """Count distinct indexed source files for a repository."""
    with storage_access():
        if not _repository_has_collection_unlocked(repository):
            return 0
        active_collection = get_repository_collection_unlocked(repository)
        result = active_collection.get(
            where={"repository": repository},
            include=["metadatas"],
        )
    return len(
        {
            metadata.get("file_path")
            for metadata in result.get("metadatas", [])
            if (
                isinstance(metadata, dict)
                and metadata.get("repository") == repository
                and metadata.get("file_path")
            )
        }
    )


def get_repository_chunk_metadata(repository, limit=500):
    """Return bounded metadata from one repository's active generation."""
    with storage_access():
        if not _repository_has_collection_unlocked(repository):
            return []
        active_collection = get_repository_collection_unlocked(repository)
        result = active_collection.get(
            where={"repository": repository},
            limit=limit,
            include=["metadatas"],
        )
    return [
        metadata
        for metadata in result.get("metadatas", [])
        if isinstance(metadata, dict) and metadata.get("repository") == repository
    ]


def repository_has_chunks(repository):
    """Return whether ChromaDB contains at least one chunk for a repository."""
    with storage_access():
        active_collection = get_repository_collection_unlocked(repository)
        result = active_collection.get(
            where={"repository": repository},
            limit=1,
            include=["metadatas"],
        )
    return bool(result.get("ids"))


def get_storage_generation():
    return _storage_generation


def register_reset_callback(callback):
    if not any(existing is callback for existing in _reset_callbacks):
        _reset_callbacks.append(callback)


def store_chunk(chunk, embedding):
    with storage_access():
        store_chunk_unlocked(chunk, embedding)


def store_chunk_unlocked(chunk, embedding):
    collection = get_collection_unlocked()
    collection.upsert(
        ids=[f"{chunk['file_path']}:{chunk['start_line']}:{chunk['end_line']}"],
        documents=[chunk["code"]],
        embeddings=[embedding],
        metadatas=[{
            "name": chunk["name"],
            "start_line": chunk["start_line"],
            "end_line": chunk["end_line"],
            "parameters": ",".join(chunk["parameters"]) if chunk["parameters"] else "",
            "type": chunk["type"],
            "repository": chunk["repository"],
            "file_path": chunk["file_path"],
            "parent_class": str(chunk["parent_class"]),
            "return_type": str(chunk["return_type"])
        }]
    )


def delete_chunks_by_file(repository, file_path):
    with storage_access():
        delete_chunks_by_file_unlocked(repository, file_path)


def delete_chunks_by_file_unlocked(repository, file_path):
        collection = get_collection_unlocked()
        collection.delete(
    where={
        "$and": [
            {"repository": repository},
            {"file_path": str(file_path)}
        ]
    }
)  

def delete_chunks_by_repository(repository):
    with storage_access():
        delete_chunks_by_repository_unlocked(repository)


def delete_chunks_by_repository_unlocked(repository):
    collection = get_collection_unlocked()
    collection.delete(
    where={
        "repository": repository
    }
)

def reset_database():
    with storage_access():
        reset_database_unlocked()


def reset_database_unlocked():
    global client, collection, _storage_generation

    for callback in tuple(_reset_callbacks):
        callback()
    client = None
    collection = None
    _storage_generation += 1

    if os.path.exists("data/chroma_db"):
        shutil.rmtree("data/chroma_db")
