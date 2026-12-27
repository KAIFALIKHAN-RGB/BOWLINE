"""Bounded universal search across the active generations of usable indexes."""

from collections import OrderedDict
import re
import time

from src.generation.context_builder import build_context
from src.generation.llm_client import generate_answer, generate_general_answer
from src.rag.code_intelligence_router import (
    build_code_intelligence_evidence,
    is_code_intelligence_question,
)
from src.retrieval import retriever
from src.storage.chroma_store import repository_has_chunks
from src.utils.repositories import load_repositories
from src.utils.repository_lock import get_repository_lock


UNIVERSAL_K_PER_REPOSITORY = 3
UNIVERSAL_THRESHOLD = 35.0
MAX_UNIVERSAL_SOURCES = 10
AMBIGUOUS_SCORE_MARGIN = 6.0
GENERAL_ANSWER_CACHE_TTL_SECONDS = 30 * 60
GENERAL_ANSWER_CACHE_MAX_ENTRIES = 64
_general_answer_cache: OrderedDict[str, tuple[float, str]] = OrderedDict()

# Questions like "How does this work?" need a topic before an answer is useful.
_AMBIGUOUS_QUESTION = re.compile(
    r"^\s*(?:how\s+(?:does|do|is|are|can|should)|what\s+(?:is|are|does|do)|"
    r"why\s+(?:is|are|does|do)|explain|describe|tell\s+me\s+about|show\s+me)\s+"
    r"(?:this|that|it|these|those)\b",
    re.IGNORECASE,
)
# Cues that tie a question to indexed code. Topical words such as "repository",
# "codebase", "used", "file" or "import" are not cues on their own, because
# general questions can use them.
_REPOSITORY_CUES = re.compile(
    r"\b(?:(?:this|my|our)\s+(?:project|application|app|codebase|repository|repo)|"
    r"in\s+(?:this|my|our)\s+(?:project|application|app|codebase|repository|repo)|"
    r"in\s+this\s+(?:system|code|app)|defined|implemented|"
    r"implementation|entry\s+point|request\s+flow|data\s+flow|"
    r"call\s+chain|source\s+code|where\s+is|where\s+does|"
    r"(?:which|what)\s+file|in\s+(?:the|this|that)\s+file|"
    r"file\s+(?:path|contains|handles|defines|imports)|"
    r"(?:imports?|imported)\s+(?:from|in|by)|"
    r"dependencies\s+(?:connected|wired|configured))\b|"
    r"\b[A-Za-z_]\w*\s*\(|\b[A-Za-z_]\w*(?:_[A-Za-z_]\w*)+\b|"
    r"\b[\w./-]+\.py\b",
    re.IGNORECASE,
)
_CROSS_REPOSITORY_CUES = re.compile(
    r"\b(?:across\s+(?:all\s+)?repositories|across\s+repos|"
    r"compare\s+(?:the\s+)?repositories|compare\s+repos|"
    r"between\s+(?:the\s+)?codebases|multiple\s+repositories)\b",
    re.IGNORECASE,
)


class UniversalSearchUnavailable(RuntimeError):
    """Raised when storage failures prevent searching any usable index."""


class UniversalGenerationUnavailable(RuntimeError):
    """Raised when the configured answer model cannot produce a response."""


class UniversalRepositoryUnavailable(RuntimeError):
    """Raised when a requested clarification choice is no longer queryable."""


def _intent(question: str) -> str:
    if _REPOSITORY_CUES.search(question) or is_code_intelligence_question(question):
        return "repository"
    if _AMBIGUOUS_QUESTION.search(question):
        return "ambiguous"
    return "general"


def clear_general_answer_cache() -> None:
    _general_answer_cache.clear()


def _general_cache_key(question: str) -> str:
    return " ".join(question.lower().split())


def _cached_general_answer(question: str) -> str | None:
    key = _general_cache_key(question)
    entry = _general_answer_cache.get(key)
    if entry is None:
        return None
    stored_at, answer = entry
    if time.monotonic() - stored_at > GENERAL_ANSWER_CACHE_TTL_SECONDS:
        _general_answer_cache.pop(key, None)
        return None
    _general_answer_cache.move_to_end(key)
    return answer


def _store_general_answer(question: str, answer: str) -> None:
    key = _general_cache_key(question)
    _general_answer_cache[key] = (time.monotonic(), answer)
    _general_answer_cache.move_to_end(key)
    while len(_general_answer_cache) > GENERAL_ANSWER_CACHE_MAX_ENTRIES:
        _general_answer_cache.popitem(last=False)


def _general_answer(question: str):
    """Serve cached answers and retry once after a transient failure."""
    cached = _cached_general_answer(question)
    if cached is not None:
        return cached
    for attempt in range(2):
        try:
            answer = generate_general_answer(question)
            _store_general_answer(question, answer)
            return answer
        except Exception as error:
            if attempt == 1:
                raise UniversalGenerationUnavailable from error
            time.sleep(0.6)


def _grounded_answer(question: str, context: str):
    """Retry once when the answer service fails a transient request."""
    for attempt in range(2):
        try:
            return generate_answer(question, context)
        except Exception as error:
            if attempt == 1:
                raise UniversalGenerationUnavailable from error
            time.sleep(0.6)


def _repository_search(question: str, repository: str) -> dict:
    """Use targeted code intelligence when it applies, else vector search."""
    if is_code_intelligence_question(question):
        try:
            evidence = build_code_intelligence_evidence(
                question,
                repository,
                k=UNIVERSAL_K_PER_REPOSITORY,
            )
        except Exception:
            evidence = None
        if evidence and evidence.get("sources"):
            return {
                "results": evidence["sources"][:UNIVERSAL_K_PER_REPOSITORY],
                "retrieval_time_ms": evidence["retrieval_time_ms"],
            }
    return retriever.search(
        query=question,
        repository=repository,
        k=UNIVERSAL_K_PER_REPOSITORY,
        threshold=UNIVERSAL_THRESHOLD,
    )


def _source_repository(chunk: dict, repository: str) -> dict:
    source = dict(chunk)
    metadata = source.get("metadata")
    metadata = dict(metadata) if isinstance(metadata, dict) else {}
    metadata["repository"] = repository
    source["metadata"] = metadata
    return source


def _result(
    question: str,
    result_kind: str,
    *,
    answer=None,
    repository=None,
    repositories=None,
    sources=None,
    retrieval_time_ms=None,
    clarification_question=None,
    partial=False,
    failed_repositories=None,
):
    return {
        "query": question,
        "search_origin": "universal",
        "result_kind": result_kind,
        "answer": answer,
        "repository": repository,
        "repositories": repositories or [],
        "sources": sources or [],
        "retrieval_time_ms": retrieval_time_ms,
        "retrieval_mode": "vector" if result_kind == "grounded" else None,
        "clarification_question": clarification_question,
        "partial": partial,
        "failed_repositories": failed_repositories or [],
    }


def run_universal_query(question: str, repository_choice: str | None = None) -> dict:
    """Route a universal query to general generation or bounded code search."""
    if not isinstance(question, str) or not question.strip():
        raise ValueError("Question cannot be empty.")
    question = question.strip()

    if repository_choice is None and _intent(question) == "general":
        answer = _general_answer(question)
        return _result(
            question,
            "general",
            answer=answer,
            sources=[],
            retrieval_time_ms=0.0,
        )

    try:
        registered = list(dict.fromkeys(load_repositories()))
    except Exception as error:
        raise UniversalSearchUnavailable("Could not load repository registrations.") from error
    if repository_choice is not None and repository_choice not in registered:
        raise UniversalRepositoryUnavailable(repository_choice)
    usable = []
    failed = []
    repositories_to_check = [repository_choice] if repository_choice else registered
    for repository in repositories_to_check:
        try:
            with get_repository_lock(repository):
                if repository in load_repositories() and repository_has_chunks(repository):
                    usable.append(repository)
        except Exception:
            failed.append(repository)

    if not usable and repositories_to_check and len(failed) == len(repositories_to_check):
        raise UniversalSearchUnavailable("Could not inspect repository indexes.")
    if repository_choice is not None and not usable:
        raise UniversalRepositoryUnavailable(repository_choice)

    repository_results = []
    retrieval_time_ms = 0.0
    retrieval_failures = list(failed)
    for repository in usable:
        try:
            with get_repository_lock(repository):
                if repository not in load_repositories() or not repository_has_chunks(repository):
                    continue
                response = _repository_search(question, repository)
            retrieval_time_ms += float(response.get("retrieval_time_ms", 0.0))
            chunks = [
                _source_repository(chunk, repository)
                for chunk in response.get("results", [])
            ]
            chunks.sort(key=lambda item: float(item.get("ranking_score", 0.0)), reverse=True)
            if chunks:
                repository_results.append({
                    "repository": repository,
                    "score": float(chunks[0].get("ranking_score", 0.0)),
                    "sources": chunks,
                })
        except Exception:
            retrieval_failures.append(repository)

    if not repository_results and usable and len(retrieval_failures) >= len(usable):
        raise UniversalSearchUnavailable("Repository retrieval is temporarily unavailable.")

    repository_results.sort(key=lambda item: item["score"], reverse=True)
    partial = bool(retrieval_failures)

    if not repository_results:
        if _intent(question) == "ambiguous":
            return _result(
                question,
                "clarification",
                repositories=usable[:5],
                retrieval_time_ms=retrieval_time_ms,
                clarification_question=(
                    "Do you want a general explanation, or should I explain a specific topic or code behavior? You can also choose a repository to search."
                ),
                partial=partial,
                failed_repositories=retrieval_failures,
            )
        return _result(
            question,
            "no_evidence",
            answer="No relevant code evidence was found in the usable indexed repositories.",
            retrieval_time_ms=retrieval_time_ms,
            partial=partial,
            failed_repositories=retrieval_failures,
        )

    top = repository_results[0]
    cross_repository = bool(_CROSS_REPOSITORY_CUES.search(question))
    if len(repository_results) > 1 and not cross_repository:
        second = repository_results[1]
        if top["score"] - second["score"] <= AMBIGUOUS_SCORE_MARGIN:
            candidates = [item["repository"] for item in repository_results[:5]]
            return _result(
                question,
                "clarification",
                repositories=candidates,
                retrieval_time_ms=retrieval_time_ms,
                clarification_question=(
                    "Several repositories contain similarly relevant code. Choose the repository to investigate."
                ),
                partial=partial,
                failed_repositories=retrieval_failures,
            )
        selected = [top]
    elif cross_repository:
        selected = repository_results
    else:
        selected = [top]

    sources = [source for item in selected for source in item["sources"]]
    sources.sort(key=lambda item: float(item.get("ranking_score", 0.0)), reverse=True)
    sources = sources[:MAX_UNIVERSAL_SOURCES]
    repositories = list(dict.fromkeys(item["repository"] for item in selected))
    context = build_context(sources, include_repository=True)
    answer = _grounded_answer(question, context)

    return _result(
        question,
        "grounded",
        answer=answer,
        repository=repositories[0] if len(repositories) == 1 else None,
        repositories=repositories,
        sources=sources,
        retrieval_time_ms=retrieval_time_ms,
        partial=partial,
        failed_repositories=retrieval_failures,
    )
