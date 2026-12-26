import src.retrieval.retriever as retriever
from threading import Event, Thread
from types import SimpleNamespace

from src.storage.storage_lock import storage_access
import pytest


@pytest.fixture(autouse=True)
def isolate_collection(monkeypatch):
    def empty_query(**kwargs):
        return {"documents": [[]], "metadatas": [[]], "distances": [[]]}

    monkeypatch.setattr(retriever, "collection", SimpleNamespace(query=empty_query))
    monkeypatch.setattr(retriever, "_managed_collection", None)


def _one_candidate(distance, name="example", file_path="lib/example.py"):
    return {
        "documents": [["def example(): pass"]],
        "metadatas": [[{
            "repository": "repo",
            "file_path": file_path,
            "name": name,
            "start_line": 1,
            "end_line": 1,
        }]],
        "distances": [[distance]],
    }


def test_strong_semantic_match_is_admitted_without_symbol_support(monkeypatch):
    monkeypatch.setattr(retriever, "get_embedding", lambda query: [0.1])
    monkeypatch.setattr(
        retriever.collection,
        "query",
        lambda **kwargs: _one_candidate(0.40, name="unrelated"),
    )

    result = retriever.search(
        "How does configuration loading work?",
        threshold=35,
    )

    assert len(result["results"]) == 1
    source = result["results"][0]
    assert source["semantic_similarity"] == 60.0
    assert source["similarity"] == 60.0
    assert source["admission_score"] == 60.0
    assert source["symbol_match"] == "none"
    assert source["symbol_bonus"] == 0.0


def test_specific_exact_symbol_contributes_to_admission(monkeypatch):
    monkeypatch.setattr(retriever, "get_embedding", lambda query: [0.1])
    monkeypatch.setattr(
        retriever.collection,
        "query",
        lambda **kwargs: _one_candidate(0.75, name="load_config"),
    )

    result = retriever.search(
        "Where is load_config defined?",
        threshold=35,
    )

    assert len(result["results"]) == 1
    source = result["results"][0]
    assert source["semantic_similarity"] == 25.0
    assert source["similarity"] == 40.0
    assert source["admission_score"] == 40.0
    assert source["symbol_match"] == "exact"
    assert source["symbol_bonus"] == 15.0


def test_generic_symbol_does_not_rescue_a_weak_semantic_match(monkeypatch):
    monkeypatch.setattr(retriever, "get_embedding", lambda query: [0.1])
    monkeypatch.setattr(
        retriever.collection,
        "query",
        lambda **kwargs: _one_candidate(
            0.81,
            name="start",
            file_path="src/dotenv/parser.py",
        ),
    )

    result = retriever.search(
        "Where does the application start?",
        threshold=30,
    )

    # Position.start() is a parser cursor helper, not an application entry point.
    # Without the old generic +15 symbol boost it stays below admission.
    assert result["results"] == []
    assert retriever._symbol_match(
        "start",
        ["where", "doe", "the", "application", "start"],
        19.14,
    ) == ("generic", 0.0)


def test_production_path_does_not_admit_a_weak_semantic_match(monkeypatch):
    monkeypatch.setattr(retriever, "get_embedding", lambda query: [0.1])
    monkeypatch.setattr(
        retriever.collection,
        "query",
        lambda **kwargs: _one_candidate(0.70, file_path="src/example.py"),
    )

    result = retriever.search(
        "How does unrelated behavior work?",
        threshold=35,
    )

    assert result["results"] == []


@pytest.mark.parametrize(
    "distance, expected_count",
    [
        (0.65, 1),
        (0.6501, 0),
    ],
)
def test_threshold_is_inclusive_on_admission_score(
    monkeypatch,
    distance,
    expected_count,
):
    monkeypatch.setattr(retriever, "get_embedding", lambda query: [0.1])
    monkeypatch.setattr(
        retriever.collection,
        "query",
        lambda **kwargs: _one_candidate(distance),
    )

    result = retriever.search("unrelated query", threshold=35)

    assert len(result["results"]) == expected_count


def test_path_adjustment_orders_only_admitted_candidates(monkeypatch):
    monkeypatch.setattr(retriever, "get_embedding", lambda query: [0.1])
    monkeypatch.setattr(
        retriever.collection,
        "query",
        lambda **kwargs: {
            "documents": [["test chunk", "source chunk"]],
            "metadatas": [[
                {
                    "repository": "repo",
                    "file_path": "tests/test_example.py",
                    "name": "test_example",
                    "start_line": 1,
                    "end_line": 1,
                },
                {
                    "repository": "repo",
                    "file_path": "src/example.py",
                    "name": "source_example",
                    "start_line": 1,
                    "end_line": 1,
                },
            ]],
            "distances": [[0.60, 0.60]],
        },
    )

    result = retriever.search("unrelated query", k=2, threshold=35)

    assert [item["metadata"]["file_path"] for item in result["results"]] == [
        "src/example.py",
        "tests/test_example.py",
    ]
    assert all(item["admission_score"] == 40.0 for item in result["results"])
    assert result["results"][0]["ranking_score"] == 43.0
    assert result["results"][1]["ranking_score"] == 37.0


def test_source_files_are_ranked_above_test_files():
    retriever.get_embedding = lambda query: [0.1, 0.2, 0.3]

    retriever.collection.query = lambda **kwargs: {
        "documents": [[
            "test chunk",
            "source chunk"
        ]],
        "metadatas": [[
            {
                "repository": "python-dotenv",
                "file_path": "tests/test_cli.py",
                "name": "test_run"
            },
            {
                "repository": "python-dotenv",
                "file_path": "src/dotenv/cli.py",
                "name": "run_command"
            }
        ]],
        "distances": [[
            0.60,
            0.62
        ]]
    }

    result = retriever.search(
        "Where is the command execution logic implemented?",
        repository="python-dotenv",
        k=2,
        threshold=30
    )

    results = result["results"]

    assert results[0]["metadata"]["file_path"] == "src/dotenv/cli.py"
    assert results[0]["metadata"]["name"] == "run_command"

    assert results[0]["similarity"] == 38.0
    assert results[0]["ranking_score"] == 41.0

    assert results[1]["similarity"] == 40.0
    assert results[1]["ranking_score"] == 37.0


def test_query_waits_for_global_storage_access(monkeypatch):
    entered = Event()
    release = Event()
    queried = Event()

    class Collection:
        def query(self, **kwargs):
            queried.set()
            return {
                "documents": [[]],
                "metadatas": [[]],
                "distances": [[]],
            }

    fake_collection = Collection()
    monkeypatch.setattr(retriever, "collection", fake_collection)
    monkeypatch.setattr(retriever, "get_embedding", lambda query: [0.1])

    def hold_storage():
        with storage_access():
            entered.set()
            release.wait(timeout=2)

    holder = Thread(target=hold_storage)
    searcher = Thread(
        target=retriever.search,
        args=("query",),
        kwargs={"threshold": 0},
    )
    holder.start()
    assert entered.wait(timeout=2)
    searcher.start()
    assert not queried.wait(timeout=0.1)

    release.set()
    holder.join(timeout=2)
    searcher.join(timeout=2)

    assert queried.is_set()

def test_repository_filter_isolated_with_source_test_ranking():
        retriever.get_embedding = lambda query: [0.1, 0.2, 0.3]

        def fake_query(**kwargs):
            repository = kwargs["where"]["repository"]

            if repository == "repo-a":
                return {
                    "documents": [[
                        "repo-a test chunk",
                        "repo-a source chunk",
                    ]],
                    "metadatas": [[
                        {
                            "repository": "repo-a",
                            "file_path": "tests/test_cli.py",
                            "name": "test_run",
                        },
                        {
                            "repository": "repo-a",
                            "file_path": "src/dotenv/cli.py",
                            "name": "run_command",
                        },
                    ]],
                    "distances": [[0.60, 0.62]],
                }

            return {
                "documents": [[
                    "repo-b test chunk",
                    "repo-b source chunk",
                ]],
                "metadatas": [[
                    {
                        "repository": "repo-b",
                        "file_path": "tests/test_cli.py",
                        "name": "test_run",
                    },
                    {
                        "repository": "repo-b",
                        "file_path": "src/dotenv/cli.py",
                        "name": "run_command",
                    },
                ]],
                "distances": [[0.60, 0.62]],
            }

        retriever.collection.query = fake_query

        for repository in ["repo-a", "repo-b"]:
            result = retriever.search(
                "Where is the command execution logic implemented?",
                repository=repository,
                k=2,
                threshold=30,
            )

            results = result["results"]

            assert len(results) == 2

            assert all(
                item["metadata"]["repository"] == repository
                for item in results
            )

            assert results[0]["metadata"]["file_path"] == "src/dotenv/cli.py"
            assert results[0]["metadata"]["name"] == "run_command"

            assert results[0]["ranking_score"] > results[1]["ranking_score"]

@pytest.mark.parametrize("k", [0, -1])
def test_search_rejects_non_positive_k(k):
    with pytest.raises(ValueError):
        retriever.search("find user model", k=k)

def test_search_handles_k_larger_than_available_chunks(monkeypatch):
    def fake_query(**kwargs):
        return {
            "documents": [["def example(): pass"]],
            "metadatas": [[{
                "repository": "repo_a",
                "file_path": "src/example.py",
                "name": "example",
                "start_line": 1,
                "end_line": 1,
            }]],
            "distances": [[0.1]],
        }

    monkeypatch.setattr(retriever.collection, "query", fake_query)
    monkeypatch.setattr(
        "src.retrieval.retriever.get_embedding",
        lambda query: [0.1, 0.2],
    )

    result = retriever.search("example", k=100000, threshold=0)

    assert len(result["results"]) == 1

def test_search_handles_missing_metadata_fields(monkeypatch):
    def fake_query(**kwargs):
        return {
            "documents": [["def example(): pass"]],
            "metadatas": [[{"repository": "repo_a"}]],
            "distances": [[0.1]],
        }

    monkeypatch.setattr(retriever.collection, "query", fake_query)
    monkeypatch.setattr(
        "src.retrieval.retriever.get_embedding",
        lambda query: [0.1, 0.2],
    )

    result = retriever.search("example", threshold=0)

    assert len(result["results"]) == 1
    assert result["results"][0]["metadata"] == {"repository": "repo_a"}

def test_search_uses_deterministic_tiebreaker(monkeypatch):
    chunks = [
        {
            "code": "def from_b(): pass",
            "metadata": {
                "repository": "repo_b",
                "file_path": "src/example.py",
                "name": "from_b",
                "start_line": 1,
                "end_line": 2,
            },
            "distance": 0.5,
        },
        {
            "code": "def from_a(): pass",
            "metadata": {
                "repository": "repo_a",
                "file_path": "src/example.py",
                "name": "from_a",
                "start_line": 1,
                "end_line": 2,
            },
            "distance": 0.5,
        },
    ]

    monkeypatch.setattr(
        "src.retrieval.retriever.get_embedding",
        lambda query: [0.1, 0.2],
    )

    def fake_query(**kwargs):
        ordered = chunks if fake_query.reverse else list(reversed(chunks))
        return {
            "documents": [[item["code"] for item in ordered]],
            "metadatas": [[item["metadata"] for item in ordered]],
            "distances": [[item["distance"] for item in ordered]],
        }

    fake_query.reverse = False
    monkeypatch.setattr(retriever.collection, "query", fake_query)
    first = retriever.search("example", k=2, threshold=0)["results"]

    fake_query.reverse = True
    second = retriever.search("example", k=2, threshold=0)["results"]

    assert [r["metadata"]["repository"] for r in first] == ["repo_a", "repo_b"]
    assert [r["metadata"]["repository"] for r in second] == ["repo_a", "repo_b"]

@pytest.mark.parametrize("query", ["", "   ", "\t\n"])
def test_search_rejects_empty_query_before_embedding(
    monkeypatch, query
):
    def fail_if_called(_query):
        pytest.fail("Embedding must not be called for an empty query")

    monkeypatch.setattr(
        "src.retrieval.retriever.get_embedding",
        fail_if_called,
    )

    with pytest.raises(ValueError, match="Query cannot be empty"):
        retriever.search(query)

def test_search_handles_none_metadata(monkeypatch):
    monkeypatch.setattr(
        "src.retrieval.retriever.get_embedding",
        lambda query: [0.1, 0.2],
    )

    def fake_query(**kwargs):
        return {
            "documents": [["example code"]],
            "metadatas": [[None]],
            "distances": [[0.1]],
        }

    monkeypatch.setattr(retriever.collection, "query", fake_query)

    result = retriever.search("example", threshold=0)

    assert result["results"] == []


def test_search_does_not_create_a_missing_collection(monkeypatch):
    monkeypatch.setattr(retriever, "collection", None)
    monkeypatch.setattr(retriever, "_managed_collection", None)
    monkeypatch.setattr(retriever, "get_embedding", lambda query: [0.1])
    monkeypatch.setattr(
        "src.retrieval.retriever.chroma_store.get_existing_collection_unlocked",
        lambda: (_ for _ in ()).throw(LookupError("collection missing")),
    )
    monkeypatch.setattr(
        retriever.chroma_store,
        "get_collection_unlocked",
        lambda: pytest.fail("retrieval must not create a collection"),
    )

    with pytest.raises(LookupError, match="collection missing"):
        retriever.search("example")
