from unittest.mock import patch

import pytest

from src.rag.pipeline import run_rag_pipeline
from src.rag.repository_overview import (
    build_repository_overview,
    is_repository_overview_question,
)


OVERVIEW_QUESTIONS = [
    "What does this repository do?",
    "What does this repo do?",
    "What does this repo contain?",
    "What does this repository contain?",
    "What can it perform?",
    "What can this repo do?",
    "What can this project perform?",
    "What is this repo about?",
    "What is this repository about?",
    "What is this project?",
    "What is it?",
    "What is this?",
    "What does it do?",
    "What does it contain?",
    "What is this repository used for?",
    "What is the purpose of this repo?",
    "What this repo contains?",
    "What this repository does?",
    "Describe this repository.",
    "Explain this project.",
    "Summarize this repo.",
    "Tell me about this codebase.",
    "Give me an overview of this project.",
    "Give me a summary of this repo.",
]

NORMAL_QUESTIONS = [
    "What does add do?",
    "What does nonexistent_function do?",
    "Where is load_config defined?",
    "How does parse_stream work?",
    "What is dependency injection?",
    "What does this function do?",
    "Which file defines main?",
    "Explain the request flow.",
]


@pytest.mark.parametrize("question", OVERVIEW_QUESTIONS)
def test_overview_questions_are_detected(question):
    assert is_repository_overview_question(question)


@pytest.mark.parametrize("question", NORMAL_QUESTIONS)
def test_code_questions_are_not_overview_questions(question):
    assert not is_repository_overview_question(question)


def _make_repo(tmp_path):
    repo = tmp_path / "AI-Resume-Analyzer"
    repo.mkdir()
    (repo / "README.md").write_text(
        "# AI Resume Analyzer\nAnalyzes resumes against job descriptions.",
        encoding="utf-8",
    )
    (repo / "requirements.txt").write_text("streamlit\npandas\n", encoding="utf-8")
    (repo / "app.py").write_text(
        '"""Streamlit entry point for the resume analyzer."""\n\n'
        "import streamlit as st\n\n"
        "def main():\n"
        '    st.title("Resume Analyzer")\n\n'
        "class ResumeParser:\n"
        "    pass\n",
        encoding="utf-8",
    )
    return repo


def test_build_repository_overview_collects_grounded_evidence(tmp_path, monkeypatch):
    repo = _make_repo(tmp_path)
    monkeypatch.setattr(
        "src.rag.repository_overview.get_repository_path",
        lambda _repository: str(repo),
    )

    overview = build_repository_overview("AI-Resume-Analyzer")

    assert overview is not None
    context = overview["context"]
    assert "Analyzes resumes against job descriptions." in context
    assert "streamlit" in context
    assert "app.py" in context
    assert "Streamlit entry point for the resume analyzer." in context
    assert "ResumeParser" in context
    assert "main" in context
    assert overview["sources"]
    for source in overview["sources"]:
        assert source["metadata"]["repository"] == "AI-Resume-Analyzer"
        assert source["metadata"]["file_path"].endswith(".py")
        assert source["code"].strip()
        assert source["source_origin"] == "vector"


def test_build_repository_overview_returns_none_without_registered_path(monkeypatch):
    monkeypatch.setattr(
        "src.rag.repository_overview.get_repository_path",
        lambda _repository: None,
    )

    assert build_repository_overview("unknown") is None


def test_build_repository_overview_returns_none_for_empty_repository(tmp_path, monkeypatch):
    empty = tmp_path / "empty_repo"
    empty.mkdir()
    monkeypatch.setattr(
        "src.rag.repository_overview.get_repository_path",
        lambda _repository: str(empty),
    )

    assert build_repository_overview("empty_repo") is None


@pytest.mark.parametrize(
    "question",
    [
        "What does this repository do?",
        "What does this repo contain?",
        "What can it perform?",
        "What is this repo about?",
    ],
)
def test_pipeline_answers_overview_without_vector_search(
    question, tmp_path, monkeypatch
):
    repo = _make_repo(tmp_path)
    monkeypatch.setattr(
        "src.rag.pipeline.get_repository_path",
        lambda _repository: str(repo),
    )
    monkeypatch.setattr(
        "src.rag.repository_overview.get_repository_path",
        lambda _repository: str(repo),
    )

    with (
        patch(
            "src.rag.pipeline.generate_repository_overview",
            return_value="This repository analyzes resumes with Streamlit.",
        ) as generate,
        patch("src.rag.pipeline.search") as search,
    ):
        result = run_rag_pipeline(question, "AI-Resume-Analyzer")

    search.assert_not_called()
    generate.assert_called_once()
    assert result["answer"] == "This repository analyzes resumes with Streamlit."
    assert result["sources"]
    assert result["retrieval_mode"] == "vector"
    assert result["retrieval_fallback"] is None


def test_web_project_overview_uses_indexed_readme_without_python(tmp_path, monkeypatch):
    intro = "# StayLux\n\nA hotel listing app."
    (tmp_path / "README.md").write_text(intro + "\n\n---\nMore", encoding="utf-8")
    monkeypatch.setattr("src.rag.repository_overview.get_repository_path", lambda _: str(tmp_path))
    monkeypatch.setattr("src.generation.llm_client.api_key", None)
    hit = {"code": intro + "\n\n---\nMore", "metadata": {
        "repository": "hotel-project", "file_path": "README.md", "start_line": 1, "end_line": 6,
    }}
    with patch("src.rag.pipeline.search", return_value={"results": [hit]}) as lookup:
        result = run_rag_pipeline("what is this repository about?", "hotel-project")
    assert lookup.call_args.kwargs["file_paths"] == ["README.md"]
    assert lookup.call_args.kwargs["start_line"] == 1
    assert intro in result["answer"]
    assert result["sources"][0]["metadata"]["end_line"] == 3


def test_pipeline_keeps_no_evidence_when_overview_has_no_files(
    tmp_path, monkeypatch
):
    empty = tmp_path / "empty_repo"
    empty.mkdir()
    monkeypatch.setattr(
        "src.rag.pipeline.get_repository_path",
        lambda _repository: str(empty),
    )
    monkeypatch.setattr(
        "src.rag.repository_overview.get_repository_path",
        lambda _repository: str(empty),
    )

    with (
        patch(
            "src.rag.pipeline.search",
            return_value={"results": [], "retrieval_time_ms": 3.0},
        ) as search,
        patch("src.rag.pipeline.generate_repository_overview") as generate,
    ):
        result = run_rag_pipeline("What does this repository do?", "empty_repo")

    search.assert_called_once()
    generate.assert_not_called()
    assert result["sources"] == []
    assert result["answer"] == "No relevant code chunks found."


def test_pipeline_keeps_code_question_on_normal_search(tmp_path, monkeypatch):
    repo = _make_repo(tmp_path)
    chunk = {
        "code": "def add(a, b): return a + b",
        "metadata": {
            "repository": "AI-Resume-Analyzer",
            "file_path": "app.py",
            "name": "add",
            "start_line": 1,
            "end_line": 1,
        },
        "distance": 0.1,
        "similarity": 90.0,
        "ranking_score": 90.0,
    }
    monkeypatch.setattr(
        "src.rag.repository_overview.get_repository_path",
        lambda _repository: str(repo),
    )

    with (
        patch(
            "src.rag.pipeline.search",
            return_value={"results": [chunk], "retrieval_time_ms": 2.0},
        ) as search,
        patch("src.rag.pipeline.build_context", return_value="CODE CONTEXT"),
        patch("src.rag.pipeline.generate_answer", return_value="add returns the sum."),
        patch("src.rag.pipeline.generate_repository_overview") as generate_overview,
    ):
        result = run_rag_pipeline("What does add do?", "AI-Resume-Analyzer")

    search.assert_called_once()
    generate_overview.assert_not_called()
    assert result["answer"] == "add returns the sum."
    assert result["sources"] == [chunk]
