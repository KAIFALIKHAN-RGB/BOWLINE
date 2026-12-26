from unittest.mock import MagicMock, patch

from src.rag.pipeline import run_rag_pipeline


def test_pipeline_forwards_threshold_without_scaling():
    mock_retrieval_output = {
        "results": [
            {
                "code": "def add(a, b):\n    return a + b",
                "metadata": {
                    "file_path": "sample.py",
                    "symbol_name": "add",
                    "start_line": 1,
                    "end_line": 2,
                },
                "distance": 0.1,
                "similarity": 90.0,
            }
        ],
        "retrieval_time_ms": 5.0,
    }

    with patch(
        "src.rag.pipeline.search",
        return_value=mock_retrieval_output,
    ) as mock_search, patch(
        "src.rag.pipeline.build_context",
        return_value="CODE CONTEXT",
    ), patch(
        "src.rag.pipeline.generate_answer",
        return_value="The add function returns the sum.",
    ):

        result = run_rag_pipeline(
            "What does add do?",
            repository="sample_repo",
            k=3,
            threshold=10,
        )

    mock_search.assert_called_once_with(
        query="What does add do?",
        repository="sample_repo",
        k=3,
        threshold=10,
    )

    assert result["answer"] == "The add function returns the sum."
    assert result["sources"] == mock_retrieval_output["results"]
    assert result["retrieval_time_ms"] == 5.0

def test_pipeline_preserves_explicit_scoring_fields():
    source = {
        "code": "def load_config(): return {}",
        "metadata": {
            "repository": "sample_repo",
            "file_path": "src/config.py",
            "name": "load_config",
            "start_line": 1,
            "end_line": 1,
        },
        "distance": 0.75,
        "semantic_similarity": 25.0,
        "similarity": 40.0,
        "admission_score": 40.0,
        "symbol_match": "exact",
        "symbol_bonus": 15.0,
        "path_adjustment": 3.0,
        "ranking_score": 43.0,
    }

    with (
        patch(
            "src.rag.pipeline.search",
            return_value={"results": [source], "retrieval_time_ms": 4.0},
        ),
        patch("src.rag.pipeline.build_context", return_value="CODE CONTEXT"),
        patch("src.rag.pipeline.generate_answer", return_value="Grounded answer"),
    ):
        result = run_rag_pipeline(
            "Where is load_config defined?",
            repository="sample_repo",
        )

    assert result["sources"] == [source]
    assert result["sources"][0]["admission_score"] == 40.0
    assert result["sources"][0]["ranking_score"] == 43.0


def test_pipeline_stops_when_no_relevant_chunks_found():
    mock_retrieval_output = {
        "results": [],
        "retrieval_time_ms": 4.0,
    }

    with patch(
        "src.rag.pipeline.search",
        return_value=mock_retrieval_output,
    ) as mock_search, patch(
        "src.rag.pipeline.build_context"
    ) as mock_build_context, patch(
        "src.rag.pipeline.generate_answer"
    ) as mock_generate_answer:

        result = run_rag_pipeline(
            "What does nonexistent_function do?",
            repository="sample_repo",
            k=3,
            threshold=10,
        )

    assert result["answer"] == "No relevant code chunks found."
    assert result["sources"] == []
    assert result["retrieval_time_ms"] == 4.0

    mock_search.assert_called_once_with(
        query="What does nonexistent_function do?",
        repository="sample_repo",
        k=3,
        threshold=10,
    )

    mock_build_context.assert_not_called()
    mock_generate_answer.assert_not_called()

def test_pipeline_runs_full_retrieval_context_and_generation_flow():
    mock_retrieval_output = {
        "results": [
            {
                "code": "def add(a, b):\n    return a + b",
                "metadata": {
                    "file_path": "sample.py",
                    "symbol_name": "add",
                    "start_line": 1,
                    "end_line": 2,
                },
                "distance": 0.1,
                "similarity": 90.0,
            }
        ],
        "retrieval_time_ms": 6.5,
    }

    with patch(
        "src.rag.pipeline.search",
        return_value=mock_retrieval_output,
    ) as mock_search, patch(
        "src.rag.pipeline.build_context",
        return_value="FILE: sample.py\nCODE:\ndef add(a, b):\n    return a + b",
    ) as mock_build_context, patch(
        "src.rag.pipeline.generate_answer",
        return_value="The add function returns the sum of two numbers.",
    ) as mock_generate_answer:

        result = run_rag_pipeline(
            "What does add do?",
            repository="sample_repo",
            k=3,
            threshold=10,
        )

    mock_search.assert_called_once_with(
        query="What does add do?",
        repository="sample_repo",
        k=3,
        threshold=10,
    )

    mock_build_context.assert_called_once_with(
        mock_retrieval_output["results"]
    )

    mock_generate_answer.assert_called_once_with(
        "What does add do?",
        "FILE: sample.py\nCODE:\ndef add(a, b):\n    return a + b",
    )

    assert result["answer"] == "The add function returns the sum of two numbers."
    assert result["sources"] == mock_retrieval_output["results"]
    assert result["retrieval_time_ms"] == 6.5

def test_pipeline_uses_graph_aware_retrieval_when_repository_path_exists():
    mock_output = {
        "results": [
            {
                "code": "def add(a, b): return a + b",
                "metadata": {
                    "file_path": "sample.py",
                    "symbol_name": "add",
                    "start_line": 1,
                    "end_line": 1,
                },
            }
        ],
        "retrieval_time_ms": 8.0,
    }

    with (
        patch("src.rag.pipeline.get_repository_path", return_value="/fake/sample_repo"),
        patch("src.rag.pipeline.build_import_graph", return_value=MagicMock()) as mock_graph,
        patch("src.rag.pipeline.graph_aware_search", return_value=mock_output) as mock_graph_search,
        patch("src.rag.pipeline.search") as mock_search,
        patch("src.rag.pipeline.build_context", return_value="CODE CONTEXT"),
        patch("src.rag.pipeline.generate_answer", return_value="Answer"),
    ):
        result = run_rag_pipeline(
            "What does add do?",
            repository="sample_repo",
            graph_aware=True,
        )

    mock_graph.assert_called_once_with("/fake/sample_repo")
    mock_graph_search.assert_called_once()
    mock_search.assert_not_called()
    assert result["answer"] == "Answer"
    assert result["retrieval_time_ms"] == 8.0


def test_pipeline_uses_vector_search_by_default_for_registered_repository():
    mock_output = {"results": [], "retrieval_time_ms": 4.0}

    with (
        patch("src.rag.pipeline.get_repository_path", return_value="/fake/sample_repo") as mock_path,
        patch("src.rag.pipeline.search", return_value=mock_output) as mock_search,
        patch("src.rag.pipeline.build_import_graph") as mock_graph,
        patch("src.rag.pipeline.graph_aware_search") as mock_graph_search,
    ):
        result = run_rag_pipeline(
            "Unknown function?",
            repository="sample_repo",
        )

    mock_path.assert_not_called()
    mock_search.assert_called_once_with(
        query="Unknown function?",
        repository="sample_repo",
        k=3,
        threshold=35.0,
    )
    mock_graph.assert_not_called()
    mock_graph_search.assert_not_called()
    assert result["sources"] == []
    assert result["retrieval_time_ms"] == 4.0


def test_pipeline_allows_explicit_graph_aware_retrieval():
    mock_output = {"results": [], "retrieval_time_ms": 8.0}

    with (
        patch("src.rag.pipeline.get_repository_path", return_value=None),
        patch("src.rag.pipeline.search", return_value=mock_output) as mock_search,
        patch("src.rag.pipeline.build_import_graph") as mock_graph,
        patch("src.rag.pipeline.graph_aware_search") as mock_graph_search,
    ):
        result = run_rag_pipeline(
            "Related function?",
            repository="sample_repo",
            graph_aware=True,
        )

    mock_search.assert_called_once_with(
        query="Related function?",
        repository="sample_repo",
        k=3,
        threshold=35.0,
    )
    mock_graph.assert_not_called()
    mock_graph_search.assert_not_called()
    assert result["sources"] == []
    assert result["retrieval_time_ms"] == 8.0


def test_pipeline_uses_vector_search_when_repository_path_missing():
    mock_output = {"results": [], "retrieval_time_ms": 4.0}

    with (
        patch("src.rag.pipeline.get_repository_path", return_value=None),
        patch("src.rag.pipeline.search", return_value=mock_output) as mock_search,
        patch("src.rag.pipeline.build_import_graph") as mock_graph,
        patch("src.rag.pipeline.graph_aware_search") as mock_graph_search,
    ):
        result = run_rag_pipeline("Unknown function?", repository="sample_repo")

    mock_search.assert_called_once()
    mock_graph.assert_not_called()
    mock_graph_search.assert_not_called()
    assert result["sources"] == []
    assert result["retrieval_time_ms"] == 4.0


def test_pipeline_reports_graph_mode_and_source_origins():
    vector = {
        "code": "def add(): return 1",
        "metadata": {"file_path": "src/main.py"},
        "distance": 0.1,
        "similarity": 90.0,
        "ranking_score": 93.0,
    }
    graph_chunk = {
        "code": "def helper(): return 1",
        "metadata": {"file_path": "src/helper.py"},
        "distance": 0.2,
        "similarity": 80.0,
        "ranking_score": 83.0,
        "source_origin": "graph",
    }
    output = {
        "results": [vector, graph_chunk],
        "retrieval_time_ms": 8.0,
    }

    with (
        patch("src.rag.pipeline.get_repository_path", return_value="/repo"),
        patch("src.rag.pipeline.build_import_graph", return_value=MagicMock()),
        patch("src.rag.pipeline.graph_aware_search", return_value=output),
        patch("src.rag.pipeline.build_context", return_value="context"),
        patch("src.rag.pipeline.generate_answer", return_value="answer"),
    ):
        result = run_rag_pipeline("Where is add?", "repo", graph_aware=True)

    assert result["retrieval_mode"] == "graph"
    assert result["retrieval_fallback"] is None
    assert result["sources"][0]["source_origin"] == "vector"
    assert result["sources"][1]["source_origin"] == "graph"


def test_pipeline_reports_graph_fallback_when_graph_retrieval_fails():
    vector_output = {
        "results": [
            {
                "code": "def add(): return 1",
                "metadata": {"file_path": "src/main.py"},
                "distance": 0.1,
                "similarity": 90.0,
                "ranking_score": 93.0,
            }
        ],
        "retrieval_time_ms": 4.0,
    }

    with (
        patch("src.rag.pipeline.get_repository_path", return_value="/repo"),
        patch("src.rag.pipeline.build_import_graph", side_effect=OSError),
        patch("src.rag.pipeline.search", return_value=vector_output),
        patch("src.rag.pipeline.build_context", return_value="context"),
        patch("src.rag.pipeline.generate_answer", return_value="answer"),
    ):
        result = run_rag_pipeline("Where is add?", "repo", graph_aware=True)

    assert result["retrieval_mode"] == "vector"
    assert result["retrieval_fallback"] == "graph_retrieval_failed"


def test_pipeline_falls_back_to_vector_search_when_graph_build_fails():
    mock_output = {"results": [], "retrieval_time_ms": 4.0}

    with (
        patch("src.rag.pipeline.get_repository_path", return_value="/fake/sample_repo"),
        patch(
            "src.rag.pipeline.build_import_graph",
            side_effect=OSError("Graph unavailable"),
        ),
        patch("src.rag.pipeline.graph_aware_search") as mock_graph_search,
        patch("src.rag.pipeline.search", return_value=mock_output) as mock_search,
    ):
        result = run_rag_pipeline("Unknown function?", repository="sample_repo")

    mock_graph_search.assert_not_called()
    mock_search.assert_called_once()
    assert result["sources"] == []
    assert result["retrieval_time_ms"] == 4.0