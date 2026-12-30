import time
import re

from src.embeddings.embedder import get_embedding
from src.storage import chroma_store
from src.storage.storage_lock import storage_access


client = None
collection = None
_managed_collection = None
_managed_generation = chroma_store.get_storage_generation()
_managed_query = None


def _invalidate_storage_handles():
    global client, collection, _managed_collection, _managed_query

    client = None
    collection = None
    _managed_collection = None
    _managed_query = None


chroma_store.register_reset_callback(_invalidate_storage_handles)


def _normalize_word(word):
    word = word.lower()

    # Common code/query alias
    if word == "args":
        return "argument"

    # Plural
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"

    if word.endswith("es") and len(word) > 4:
        return word[:-2]

    if word.endswith("s") and len(word) > 3:
        return word[:-1]

    # Verb forms
    # parsing -> parse
    if word.endswith("ing") and len(word) > 5:
        base = word[:-3]

        if base.endswith("s"):
            return base + "e"

        return base

    # parsed -> parse
    if word.endswith("ed") and len(word) > 4:
        base = word[:-2]

        if base.endswith("s"):
            return base + "e"

        return base

    return word


EXACT_SYMBOL_BONUS = 15.0
MIN_SEMANTIC_FOR_SYMBOL_BONUS = 10.0
MAX_SCORE = 100.0

# Single-word identifiers that are too common to establish relevance on their own.
# Multi-word identifiers such as load_dotenv or parse_stream remain specific.
_GENERIC_SYMBOL_WORDS = frozenset({
    "add",
    "append",
    "build",
    "call",
    "check",
    "close",
    "create",
    "delete",
    "do",
    "error",
    "execute",
    "get",
    "handle",
    "init",
    "initialize",
    "item",
    "items",
    "load",
    "main",
    "open",
    "parse",
    "process",
    "read",
    "remove",
    "result",
    "run",
    "save",
    "set",
    "setup",
    "start",
    "stop",
    "test",
    "update",
    "value",
    "write",
})


def _symbol_words(symbol_name):
    return [
        _normalize_word(word)
        for word in re.findall(
            r"[a-zA-Z0-9]+",
            str(symbol_name or "").lower().replace("_", " ")
        )
    ]


def _contains_ordered_phrase(words, phrase):
    width = len(phrase)
    return bool(width) and any(
        words[index:index + width] == phrase
        for index in range(len(words) - width + 1)
    )


def _symbol_match(symbol_name, query_word_list, semantic_similarity):
    """Return symbol-match kind and its contribution to admission."""
    symbol_words = _symbol_words(symbol_name)

    if not symbol_words or not _contains_ordered_phrase(
        query_word_list,
        symbol_words,
    ):
        return "none", 0.0

    if len(symbol_words) == 1 and symbol_words[0] in _GENERIC_SYMBOL_WORDS:
        return "generic", 0.0

    if semantic_similarity < MIN_SEMANTIC_FOR_SYMBOL_BONUS:
        return "insufficient_semantic_support", 0.0

    return "exact", EXACT_SYMBOL_BONUS


def search(query, repository=None, k=3, threshold=35.0, file_paths=None, *, start_line=None):
    global client, collection, _managed_collection
    global _managed_generation, _managed_query

    """
    Search the codebase for the most relevant code chunks.

    Args:
        query: User's search query.
        repository: Optional repository name used to restrict retrieval.
        k: Maximum number of final results to return.
        threshold: Minimum admission score required. This is compared before
            any file-path ranking adjustment.

    Returns:
        A dictionary containing:
        - results: Admitted code chunks ranked by ranking_score.
        - retrieval_time_ms: Retrieval time in milliseconds.

    Each result distinguishes semantic_similarity (raw vector similarity),
    admission_score (semantic similarity plus a supported exact-symbol
    contribution), and ranking_score (admission score plus a file-path
    preference). ``similarity`` remains an alias for admission_score so the
    existing response contract keeps its meaning.
    """
    if not isinstance(query, str) or not query.strip():
        raise ValueError("Query cannot be empty.")

    if not isinstance(k, int) or isinstance(k, bool) or k <= 0:
        raise ValueError("k must be a positive integer.")

    # Start measuring end-to-end retrieval time
    start_time = time.perf_counter()

    # Convert the user's query into an embedding
    query_embedding = get_embedding(query)

    # Normalize query into an ordered word list for exact symbol matching.
    query_word_list = [
        _normalize_word(word)
        for word in re.findall(
            r"[a-zA-Z0-9]+",
            query.lower()
        )
    ]

    # Apply repository filter when requested
    where_filter = None

    if repository is not None and file_paths:
        where_filter = {
            "$and": [
                {"repository": repository},
                {"file_path": {"$in": list(file_paths)}},
            ]
        }
    elif repository is not None:
        where_filter = {
            "repository": repository
        }
    elif file_paths:
        where_filter = {
            "file_path": {"$in": list(file_paths)}
        }

    if start_line is not None:
        if not repository or not file_paths:
            raise ValueError("A line lookup requires a repository and file.")
        where_filter["$and"].append({"start_line": start_line})

    # Over-fetch candidates so admission and ranking can influence the final
    # top-k results.
    candidate_count = max(k * 10, 50)

    # Retrieve a larger candidate pool from ChromaDB
    with storage_access():
        active_collection = collection
        # Tests and embedding clients may explicitly inject an unmanaged
        # collection. Production repository queries resolve through the active
        # generation manifest on every call, so staging collections stay hidden.
        injected_collection = collection is not None and _managed_collection is None
        managed_collection_invalid = (
            collection is _managed_collection
            and collection is not None
            and _managed_generation != chroma_store.get_storage_generation()
            and getattr(collection.query, "__func__", collection.query)
            is getattr(_managed_query, "__func__", _managed_query)
        )
        if repository is not None and not injected_collection:
            active_collection = chroma_store.get_repository_collection_unlocked(
                repository
            )
            client = chroma_store.client
        elif collection is None or managed_collection_invalid:
            # Retrieval must not create an empty collection as a side effect.
            active_collection = chroma_store.get_existing_collection_unlocked()
            client = chroma_store.client
            collection = active_collection
            _managed_collection = active_collection
            _managed_generation = chroma_store.get_storage_generation()
            _managed_query = active_collection.query
        results = active_collection.query(
            query_embeddings=[query_embedding],
            n_results=candidate_count,
            where=where_filter
        )

    relevant_results = []
    seen_chunks = set()

    # Extract returned data
    documents = results["documents"][0]
    metadatas = results["metadatas"][0]
    distances = results["distances"][0]

    # Process and filter retrieved candidates
    for document, metadata, distance in zip(
        documents,
        metadatas,
        distances
    ):
        if not isinstance(metadata, dict):
            continue

        # Raw semantic similarity is the only vector-derived score.
        semantic_similarity = min(
            MAX_SCORE,
            max(0.0, (1 - distance) * 100)
        )

        # A specific exact symbol may support relevance. Generic symbols do not.
        symbol_match, symbol_bonus = _symbol_match(
            metadata.get("name", ""),
            query_word_list,
            semantic_similarity,
        )
        admission_score = min(MAX_SCORE, semantic_similarity + symbol_bonus)

        # Admission is semantic relevance plus supported exact-symbol evidence.
        # File-path preferences must not manufacture relevance.
        if admission_score < threshold:
            continue

        # Prefer production code over test fixtures when ordering admitted
        # candidates. This adjustment does not affect admission.
        file_path = metadata.get("file_path", "").replace("\\", "/")
        path_adjustment = 0.0

        if file_path.startswith("src/") or "/src/" in file_path:
            path_adjustment = 3.0
        elif file_path.startswith("tests/") or "/tests/" in file_path:
            path_adjustment = -3.0

        ranking_score = admission_score + path_adjustment

        # Create a unique identity for each code chunk
        chunk_key = (
            metadata.get("repository"),
            metadata.get("file_path"),
            metadata.get("start_line"),
            metadata.get("end_line")
        )

        # Skip duplicate chunks
        if chunk_key in seen_chunks:
            continue

        seen_chunks.add(chunk_key)

        # Store clean, structured result. ``similarity`` is retained as the
        # backward-compatible name for the admission score.
        relevant_results.append({
            "code": document,
            "metadata": metadata,
            "distance": distance,
            "semantic_similarity": round(semantic_similarity, 2),
            "similarity": round(admission_score, 2),
            "admission_score": round(admission_score, 2),
            "symbol_match": symbol_match,
            "symbol_bonus": round(symbol_bonus, 2),
            "path_adjustment": round(path_adjustment, 2),
            "ranking_score": round(ranking_score, 2),
        })

    # Re-rank admitted results by the explicit ranking score.
    relevant_results.sort(
        key=lambda result: (
            -result["ranking_score"],
            result["metadata"].get("repository") or "",
            result["metadata"].get("file_path") or "",
            result["metadata"].get("start_line", 0) or 0,
            result["metadata"].get("end_line", 0) or 0,
        )
    )

    # Return only the requested number of final results
    MAX_PER_SYMBOL_NAME = 2

    seen_names = {}
    diverse_results = []

    for result in relevant_results:
        name = result["metadata"].get("name", "")

        if name and seen_names.get(name, 0) >= MAX_PER_SYMBOL_NAME:
            continue

        diverse_results.append(result)

        if name:
            seen_names[name] = seen_names.get(name, 0) + 1

        if len(diverse_results) >= k:
            break

    relevant_results = diverse_results

    # Calculate total retrieval time in milliseconds
    retrieval_time_ms = (
        time.perf_counter() - start_time
    ) * 1000

    # Return API-ready structured data
    return {
        "results": relevant_results,
        "retrieval_time_ms": round(retrieval_time_ms, 2)
    }
