from contextlib import nullcontext
from unittest.mock import patch
import pytest

from src.api.app import app, UniversalQueryRequest, UniversalQueryResponse, query_universal
from src.rag import universal_pipeline as universal


@pytest.fixture(autouse=True)
def _clear_general_answer_cache():
    universal.clear_general_answer_cache()
    yield
    universal.clear_general_answer_cache()


def _chunk(repository, path, score):
    return {
        "code": f"def from_{repository.replace('-', '_')}(): return True",
        "metadata": {
            "repository": repository,
            "file_path": path,
            "name": "from_repository",
            "type": "function",
            "start_line": 1,
            "end_line": 1,
            "parameters": "",
            "parent_class": "None",
            "return_type": "bool",
        },
        "distance": 0.1,
        "semantic_similarity": score,
        "similarity": score,
        "admission_score": score,
        "symbol_match": "none",
        "symbol_bonus": 0.0,
        "path_adjustment": 0.0,
        "ranking_score": score,
        "source_origin": "vector",
    }


def _install_search(monkeypatch, repositories, scores):
    monkeypatch.setattr(universal, "load_repositories", lambda: list(repositories))
    monkeypatch.setattr(universal, "repository_has_chunks", lambda _repository: True)
    monkeypatch.setattr(universal, "get_repository_lock", lambda _repository: nullcontext())

    def search(query, repository, k, threshold):
        assert query
        assert k == universal.UNIVERSAL_K_PER_REPOSITORY
        assert threshold == universal.UNIVERSAL_THRESHOLD
        score = scores.get(repository)
        return {
            "results": [_chunk(repository, "src/main.py", score)] if score is not None else [],
            "retrieval_time_ms": 4.0,
        }

    monkeypatch.setattr(universal.retriever, "search", search)


def test_general_question_uses_separate_prompt_without_repository_search(monkeypatch):
    monkeypatch.setattr(
        universal,
        "generate_general_answer",
        lambda question: f"General explanation for {question}",
    )
    with patch.object(universal, "load_repositories", side_effect=AssertionError("must not search repositories")):
        results = [
            universal.run_universal_query(question)
            for question in ("What is dependency injection?", "Explain dependency injection.")
        ]

    for result in results:
        assert result["result_kind"] == "general"
        assert result["answer"].startswith("General explanation")
        assert result["repository"] is None
        assert result["sources"] == []
        assert result["search_origin"] == "universal"


def test_general_question_about_repositories_uses_general_answer(monkeypatch):
    monkeypatch.setattr(
        universal,
        "generate_general_answer",
        lambda question: f"General explanation for {question}",
    )
    with patch.object(universal, "load_repositories", side_effect=AssertionError("must not search repositories")):
        results = [
            universal.run_universal_query(question)
            for question in (
                "What is a repository?",
                "What is a codebase RAG system?",
                "How does a codebase RAG system work?",
                "Explain how repositories work.",
            )
        ]

    for result in results:
        assert result["result_kind"] == "general"
        assert result["answer"].startswith("General explanation")
        assert result["sources"] == []


def test_general_python_questions_use_general_answer(monkeypatch):
    monkeypatch.setattr(
        universal,
        "generate_general_answer",
        lambda question: f"General explanation for {question}",
    )
    with patch.object(universal, "load_repositories", side_effect=AssertionError("must not search repositories")):
        results = [
            universal.run_universal_query(question)
            for question in (
                "What is Python?",
                "What is Python used for?",
                "Why is Python popular?",
                "Tell me about Python.",
                "Python vs Java",
                "How does a codebase RAG system work?",
            )
        ]

    for result in results:
        assert result["result_kind"] == "general"
        assert result["answer"].startswith("General explanation")
        assert result["sources"] == []


def test_code_reference_questions_still_search_code(monkeypatch):
    _install_search(monkeypatch, ["repo-a"], {"repo-a": 90.0})
    monkeypatch.setattr(universal, "generate_answer", lambda _question, _context: "Grounded answer")

    for question in (
        "What does load_dotenv do?",
        "Which file contains the retriever?",
        "Where is load_dotenv implemented?",
    ):
        result = universal.run_universal_query(question)
        assert result["result_kind"] == "grounded", question


def test_general_answer_cache_reuses_previous_answer(monkeypatch):
    calls = []

    def generate(question):
        calls.append(question)
        return f"Answer {len(calls)}"

    monkeypatch.setattr(universal, "generate_general_answer", generate)

    first = universal.run_universal_query("What is Python?")
    second = universal.run_universal_query("  what is   python? ")

    assert len(calls) == 1
    assert first["result_kind"] == "general"
    assert second["answer"] == first["answer"]


def test_general_answer_cache_drops_expired_answers(monkeypatch):
    calls = []
    now = [1000.0]

    def generate(question):
        calls.append(question)
        return "Fresh answer"

    monkeypatch.setattr(universal, "generate_general_answer", generate)
    monkeypatch.setattr(universal.time, "monotonic", lambda: now[0])

    universal.run_universal_query("What is Python?")
    now[0] += universal.GENERAL_ANSWER_CACHE_TTL_SECONDS + 1
    universal.run_universal_query("What is Python?")

    assert len(calls) == 2


def test_general_answer_retries_one_transient_failure(monkeypatch):
    attempts = []

    def flaky(question):
        attempts.append(question)
        if len(attempts) == 1:
            raise RuntimeError("temporary failure")
        return "Recovered answer"

    monkeypatch.setattr(universal, "generate_general_answer", flaky)
    monkeypatch.setattr(universal.time, "sleep", lambda _seconds: None)

    result = universal.run_universal_query("What is Python?")

    assert len(attempts) == 2
    assert result["result_kind"] == "general"
    assert result["answer"] == "Recovered answer"


def test_grounded_answer_retries_one_transient_failure(monkeypatch):
    _install_search(monkeypatch, ["repo-a"], {"repo-a": 90.0})
    attempts = []

    def flaky(_question, _context):
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("temporary failure")
        return "Recovered grounded answer"

    monkeypatch.setattr(universal, "generate_answer", flaky)
    monkeypatch.setattr(universal.time, "sleep", lambda _seconds: None)

    result = universal.run_universal_query("Where is load_config defined?")

    assert len(attempts) == 2
    assert result["result_kind"] == "grounded"
    assert result["answer"] == "Recovered grounded answer"


def test_demonstrative_repository_question_still_searches_code(monkeypatch):
    _install_search(monkeypatch, ["repo-a"], {"repo-a": 90.0})
    monkeypatch.setattr(universal, "generate_answer", lambda _question, _context: "Grounded answer")

    result = universal.run_universal_query("Explain how this repository handles config loading.")

    assert result["result_kind"] == "grounded"
    assert result["repository"] == "repo-a"


def test_repository_question_uses_best_usable_repository_and_preserves_source_identity(monkeypatch):
    _install_search(monkeypatch, ["repo-a", "repo-b"], {"repo-a": 92.0, "repo-b": 70.0})
    generated = {}

    def generate(question, context):
        generated["question"] = question
        generated["context"] = context
        return "Grounded answer"

    monkeypatch.setattr(universal, "generate_answer", generate)

    result = universal.run_universal_query("Where is load_config defined?")

    assert result["result_kind"] == "grounded"
    assert result["repository"] == "repo-a"
    assert result["repositories"] == ["repo-a"]
    assert result["sources"][0]["metadata"]["repository"] == "repo-a"
    assert "Repository: repo-a" in generated["context"]
    assert "Repository: repo-b" not in generated["context"]


def test_universal_preserves_explicit_retrieval_scoring_fields(monkeypatch):
    _install_search(monkeypatch, ["repo-a"], {"repo-a": 92.0})
    monkeypatch.setattr(universal, "generate_answer", lambda _question, _context: "Grounded")

    result = universal.run_universal_query("Where is load_config defined?")

    source = result["sources"][0]
    assert source["semantic_similarity"] == 92.0
    assert source["admission_score"] == 92.0
    assert source["symbol_match"] == "none"
    assert source["ranking_score"] == 92.0


def test_similarly_relevant_repositories_require_clarification(monkeypatch):
    _install_search(monkeypatch, ["repo-a", "repo-b"], {"repo-a": 90.0, "repo-b": 88.0})
    monkeypatch.setattr(
        universal,
        "generate_answer",
        lambda *_args: (_ for _ in ()).throw(AssertionError("must not guess")),
    )

    result = universal.run_universal_query("Where is config initialized?")

    assert result["result_kind"] == "clarification"
    assert result["repositories"] == ["repo-a", "repo-b"]
    assert result["sources"] == []
    assert "similarly relevant" in result["clarification_question"]


def test_explicit_cross_repository_question_keeps_attributed_sources(monkeypatch):
    _install_search(monkeypatch, ["repo-a", "repo-b"], {"repo-a": 90.0, "repo-b": 88.0})
    monkeypatch.setattr(universal, "generate_answer", lambda _question, _context: "Compared answer")

    result = universal.run_universal_query(
        "Compare repositories: where is config initialized?"
    )

    assert result["result_kind"] == "grounded"
    assert result["repository"] is None
    assert result["repositories"] == ["repo-a", "repo-b"]
    assert {source["metadata"]["repository"] for source in result["sources"]} == {
        "repo-a",
        "repo-b",
    }


def test_repository_specific_query_with_no_matching_evidence_is_honest(monkeypatch):
    _install_search(monkeypatch, ["repo-a"], {})

    result = universal.run_universal_query("Where is missing_handler defined?")

    assert result["result_kind"] == "no_evidence"
    assert result["sources"] == []
    assert result["repository"] is None
    assert "No relevant code evidence" in result["answer"]


def test_ambiguous_query_without_evidence_requests_intent_clarification(monkeypatch):
    _install_search(monkeypatch, ["repo-a"], {})

    result = universal.run_universal_query("How does this work?")

    assert result["result_kind"] == "clarification"
    assert "general explanation" in result["clarification_question"]
    assert result["sources"] == []


def test_repository_storage_errors_are_reported_as_temporarily_unavailable(monkeypatch):
    _install_search(monkeypatch, ["repo-a"], {})
    monkeypatch.setattr(
        universal,
        "repository_has_chunks",
        lambda _repository: (_ for _ in ()).throw(RuntimeError("storage failure")),
    )

    with pytest.raises(universal.UniversalSearchUnavailable):
        universal.run_universal_query("Where is config defined?")


def test_repository_choice_limits_universal_search_to_selected_candidate(monkeypatch):
    searched = []
    _install_search(monkeypatch, ["repo-a", "repo-b"], {"repo-a": 80.0, "repo-b": 90.0})
    monkeypatch.setattr(universal, "generate_answer", lambda *_args: "Grounded answer")
    original_search = universal.retriever.search

    def record_search(query, repository, k, threshold):
        searched.append(repository)
        return original_search(query, repository, k, threshold)

    monkeypatch.setattr(universal.retriever, "search", record_search)
    result = universal.run_universal_query("Where is config initialized?", repository_choice="repo-a")

    assert searched == ["repo-a"]
    assert result["repository"] == "repo-a"
    assert result["repositories"] == ["repo-a"]


@pytest.mark.parametrize(
    "question",
    [
        "What is Python?",
        "What is Python used for?",
        "Why is Python popular?",
        "Tell me about Python.",
        "Python vs Java",
        "What is a repository?",
        "What is a codebase RAG system?",
        "How does a codebase RAG system work?",
        "Explain how repositories work.",
        "What is dependency injection?",
        "What is a file in python?",
        "Explain HTTP in simple words",
        "What is a REST API?",
        "How do embeddings work?",
        "What is cosine similarity?",
    ],
)
def test_routing_sends_general_questions_to_general_answer(question):
    assert universal._intent(question) == "general"


@pytest.mark.parametrize(
    "question",
    [
        "How does this work?",
        "What is this?",
        "Explain that",
        "Tell me about it",
        "Why is it slow?",
    ],
)
def test_routing_marks_demonstrative_questions_as_ambiguous(question):
    assert universal._intent(question) == "ambiguous"


@pytest.mark.parametrize(
    "question",
    [
        "Where is load_dotenv implemented?",
        "What does load_dotenv do?",
        "Which file contains the retriever?",
        "Where is config defined?",
        "Explain how this repository handles config loading.",
        "In this project, how is authentication handled?",
        "What is the entry point?",
        "How does the request flow work?",
        "Show me the call chain for indexing",
        "Which file imports dotenv?",
        "Read src/main.py",
    ],
)
def test_routing_sends_code_questions_to_repository_search(question):
    assert universal._intent(question) == "repository"


def test_universal_endpoint_serializes_typed_general_result():
    route = next(
        route for route in app.routes
        if getattr(route, "path", None) == "/query/universal"
        and "POST" in getattr(route, "methods", set())
    )
    assert route.endpoint is query_universal
    assert route.response_model is UniversalQueryResponse

    response = UniversalQueryResponse.model_validate({
        "query": "What is dependency injection?",
        "search_origin": "universal",
        "result_kind": "general",
        "answer": "Dependency injection supplies dependencies to a component.",
        "repositories": [],
        "sources": [],
        "retrieval_time_ms": 0.0,
        "partial": False,
        "failed_repositories": [],
    }).model_dump(exclude_none=True)

    assert response["result_kind"] == "general"
    assert response["sources"] == []
    assert response["search_origin"] == "universal"


def test_universal_endpoint_rejects_blank_query():
    from pydantic import ValidationError

    try:
        UniversalQueryRequest(query="   ")
    except ValidationError as error:
        assert error.errors()[0]["type"] == "value_error"
    else:
        raise AssertionError("Blank universal queries must be rejected.")
