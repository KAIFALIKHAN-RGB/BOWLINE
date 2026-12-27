from contextlib import nullcontext
from unittest.mock import patch

import pytest

from src.rag import code_intelligence_router as router
from src.rag import universal_pipeline as universal
from src.rag.code_intelligence_router import (
    build_code_intelligence_evidence,
    detect_code_intelligence_intents,
    is_code_intelligence_question,
)
from src.rag.pipeline import run_rag_pipeline


def _make_repo(tmp_path):
    repo = tmp_path / "demo"
    (repo / "src" / "api").mkdir(parents=True)
    (repo / "src" / "rag").mkdir(parents=True)
    (repo / "frontend" / "src").mkdir(parents=True)
    for package in ("src", "src/api", "src/rag"):
        (repo / package / "__init__.py").write_text("", encoding="utf-8")

    (repo / "src" / "api" / "server.py").write_text(
        '"""API entry point."""\n'
        "import os\n\n"
        "def main():\n"
        "    import uvicorn\n"
        '    uvicorn.run("src.api.app:app", host="127.0.0.1", port=8000)\n\n'
        'if __name__ == "__main__":\n'
        "    main()\n",
        encoding="utf-8",
    )
    (repo / "src" / "api" / "app.py").write_text(
        "from fastapi import FastAPI\n"
        "from src.rag.pipeline import run_rag_pipeline\n\n"
        'app = FastAPI(title="Demo API")\n\n'
        '@app.get("/health")\n'
        "def health():\n"
        '    return {"status": "healthy"}\n\n'
        '@app.post("/query")\n'
        "def query():\n"
        "    return run_rag_pipeline()\n",
        encoding="utf-8",
    )
    (repo / "src" / "rag" / "pipeline.py").write_text(
        'def run_rag_pipeline():\n    return "answer"\n',
        encoding="utf-8",
    )
    (repo / "requirements.txt").write_text(
        "chromadb==1.5.9\nfastapi==0.141.1\nuvicorn==0.50.2\n",
        encoding="utf-8",
    )
    (repo / "frontend" / "src" / "App.tsx").write_text(
        "import { useState } from 'react';\n"
        "export default function App() { return null; }\n",
        encoding="utf-8",
    )
    (repo / "frontend" / "package.json").write_text(
        '{\n  "dependencies": {\n    "react": "^19.0.0",\n    "vite": "^8.0.0"\n  }\n}\n',
        encoding="utf-8",
    )
    return repo


TARGETED_QUESTIONS = [
    ("How does the application start?", "startup"),
    ("What is the entry point?", "startup"),
    ("How does this app boot?", "startup"),
    ("Where is the main entry point?", "startup"),
    ("Which routes are defined?", "routing"),
    ("How are API endpoints defined?", "routing"),
    ("Which web framework does this repository use?", "framework"),
    ("FastAPI", "framework"),
    ("How is FastAPI used in this project?", "framework"),
]

NON_TARGETED_QUESTIONS = [
    "What does add do?",
    "Where is load_config defined?",
    "How does parse_stream work?",
    "What is dependency injection?",
    "What is Python?",
    "Explain HTTP in simple words",
    "What is a REST API?",
    "Explain how this repository handles config loading.",
    "What does this repository do?",
    "Explain the request flow.",
]


@pytest.mark.parametrize(("question", "intent"), TARGETED_QUESTIONS)
def test_targeted_intents_are_detected(question, intent):
    assert intent in detect_code_intelligence_intents(question)
    assert is_code_intelligence_question(question)


@pytest.mark.parametrize("question", NON_TARGETED_QUESTIONS)
def test_regular_questions_are_not_targeted(question):
    assert detect_code_intelligence_intents(question) == []
    assert not is_code_intelligence_question(question)


def test_startup_evidence_uses_entry_point_and_app_setup(tmp_path, monkeypatch):
    repo = _make_repo(tmp_path)
    monkeypatch.setattr(router, "get_repository_path", lambda _name: str(repo))

    evidence = build_code_intelligence_evidence(
        "How does the application start?", "demo"
    )

    assert evidence is not None
    assert evidence["intents"] == ["startup"]
    files = [source["metadata"]["file_path"] for source in evidence["sources"]]
    assert files[0] == "src/api/server.py"
    assert "src/api/app.py" in files
    server = evidence["sources"][0]
    assert 'uvicorn.run("src.api.app:app"' in server["code"]
    app_source = next(
        source for source in evidence["sources"]
        if source["metadata"]["file_path"] == "src/api/app.py"
    )
    assert "app = FastAPI(" in app_source["code"]


def test_routing_evidence_maps_decorated_routes(tmp_path, monkeypatch):
    repo = _make_repo(tmp_path)
    monkeypatch.setattr(router, "get_repository_path", lambda _name: str(repo))

    evidence = build_code_intelligence_evidence("Which routes are defined?", "demo")

    assert evidence is not None
    routes = evidence["sources"][0]
    assert routes["metadata"]["file_path"] == "src/api/app.py"
    assert routes["metadata"]["name"] == "routes"
    assert '@app.get("/health")' in routes["code"]
    assert "def health" in routes["code"]
    assert '@app.post("/query")' in routes["code"]
    assert "def query" in routes["code"]
    assert any(
        "app = FastAPI(" in source["code"] for source in evidence["sources"]
    )


def test_framework_evidence_uses_manifest_and_imports(tmp_path, monkeypatch):
    repo = _make_repo(tmp_path)
    monkeypatch.setattr(router, "get_repository_path", lambda _name: str(repo))

    evidence = build_code_intelligence_evidence("FastAPI", "demo")

    assert evidence is not None
    files = [source["metadata"]["file_path"] for source in evidence["sources"]]
    assert "requirements.txt" in files
    manifest = evidence["sources"][files.index("requirements.txt")]
    assert "fastapi==0.141.1" in manifest["code"]
    app_source = next(
        source for source in evidence["sources"]
        if source["metadata"]["file_path"] == "src/api/app.py"
    )
    assert "from fastapi import FastAPI" in app_source["code"]
    assert "app = FastAPI(" in app_source["code"]


def test_generic_framework_question_detects_frontend_stack(tmp_path, monkeypatch):
    repo = _make_repo(tmp_path)
    monkeypatch.setattr(router, "get_repository_path", lambda _name: str(repo))

    evidence = build_code_intelligence_evidence(
        "Which web framework does this repository use?", "demo"
    )

    assert evidence is not None
    files = [source["metadata"]["file_path"] for source in evidence["sources"]]
    assert "frontend/package.json" in files
    assert "frontend/src/App.tsx" in files
    assert "src/api/app.py" in files
    frontend = next(
        source for source in evidence["sources"]
        if source["metadata"]["file_path"] == "frontend/src/App.tsx"
    )
    assert "from 'react'" in frontend["code"]


def test_evidence_chunks_follow_source_contract(tmp_path, monkeypatch):
    repo = _make_repo(tmp_path)
    monkeypatch.setattr(router, "get_repository_path", lambda _name: str(repo))

    evidence = build_code_intelligence_evidence("How does the application start?", "demo")

    for source in evidence["sources"]:
        metadata = source["metadata"]
        assert metadata["repository"] == "demo"
        assert metadata["file_path"]
        assert metadata["type"]
        assert metadata["start_line"] >= 1
        assert metadata["end_line"] >= metadata["start_line"]
        assert source["code"].strip()
        assert source["ranking_score"] == 100.0
        assert source["source_origin"] == "vector"


def test_evidence_is_none_without_registered_path(monkeypatch):
    monkeypatch.setattr(router, "get_repository_path", lambda _name: None)

    assert build_code_intelligence_evidence("How does the application start?", "unknown") is None


def test_evidence_is_none_for_repository_without_matching_evidence(tmp_path, monkeypatch):
    repo = tmp_path / "plain"
    repo.mkdir()
    (repo / "src").mkdir()
    (repo / "src" / "maths.py").write_text(
        "def add(a, b):\n    return a + b\n", encoding="utf-8"
    )
    monkeypatch.setattr(router, "get_repository_path", lambda _name: str(repo))

    assert build_code_intelligence_evidence("How does the application start?", "plain") is None
    assert build_code_intelligence_evidence("FastAPI", "plain") is None


def test_evidence_is_none_for_non_targeted_question(tmp_path, monkeypatch):
    repo = _make_repo(tmp_path)
    monkeypatch.setattr(router, "get_repository_path", lambda _name: str(repo))

    assert build_code_intelligence_evidence("What does add do?", "demo") is None


def test_pipeline_uses_targeted_evidence_and_bypasses_vector_search(tmp_path, monkeypatch):
    repo = _make_repo(tmp_path)
    monkeypatch.setattr(router, "get_repository_path", lambda _name: str(repo))

    with (
        patch("src.rag.pipeline.search") as search,
        patch("src.rag.pipeline.build_context", return_value="CONTEXT") as build_context,
        patch(
            "src.rag.pipeline.generate_answer",
            return_value="The server starts through uvicorn.",
        ) as generate,
    ):
        result = run_rag_pipeline("How does the application start?", "demo")

    search.assert_not_called()
    build_context.assert_called_once()
    generate.assert_called_once_with(
        "How does the application start?", "CONTEXT"
    )
    assert result["answer"] == "The server starts through uvicorn."
    assert result["retrieval_mode"] == "vector"
    assert result["retrieval_fallback"] is None
    files = [source["metadata"]["file_path"] for source in result["sources"]]
    assert "src/api/server.py" in files
    assert all(source["source_origin"] == "vector" for source in result["sources"])


def test_pipeline_answers_framework_question_from_manifest_and_setup(tmp_path, monkeypatch):
    repo = _make_repo(tmp_path)
    monkeypatch.setattr(router, "get_repository_path", lambda _name: str(repo))

    with (
        patch("src.rag.pipeline.search") as search,
        patch("src.rag.pipeline.build_context", return_value="CONTEXT"),
        patch("src.rag.pipeline.generate_answer", return_value="FastAPI is used."),
    ):
        result = run_rag_pipeline("FastAPI", "demo")

    search.assert_not_called()
    files = [source["metadata"]["file_path"] for source in result["sources"]]
    assert "requirements.txt" in files
    assert "src/api/app.py" in files


def test_pipeline_falls_back_to_vector_search_without_targeted_evidence(tmp_path, monkeypatch):
    repo = tmp_path / "plain"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "pipeline.py").write_text(
        'def run_rag_pipeline():\n    return "answer"\n', encoding="utf-8"
    )
    monkeypatch.setattr(router, "get_repository_path", lambda _name: str(repo))
    chunk = {
        "code": 'def run_rag_pipeline():\n    return "answer"',
        "metadata": {
            "repository": "plain",
            "file_path": "src/pipeline.py",
            "name": "run_rag_pipeline",
            "start_line": 1,
            "end_line": 2,
        },
        "distance": 0.1,
        "similarity": 90.0,
        "ranking_score": 90.0,
    }

    with (
        patch(
            "src.rag.pipeline.search",
            return_value={"results": [chunk], "retrieval_time_ms": 3.0},
        ) as search,
        patch("src.rag.pipeline.build_context", return_value="CONTEXT"),
        patch("src.rag.pipeline.generate_answer", return_value="Vector answer"),
    ):
        # Framework intent, but the repository has no FastAPI evidence.
        result = run_rag_pipeline("FastAPI", "plain", threshold=35.0)

    search.assert_called_once_with(
        query="FastAPI",
        repository="plain",
        k=3,
        threshold=35.0,
    )
    assert result["answer"] == "Vector answer"


def test_universal_intent_routes_broad_questions_to_repository_search():
    assert universal._intent("How does the application start?") == "repository"
    assert universal._intent("Which routes are defined?") == "repository"
    assert universal._intent("FastAPI") == "repository"
    assert universal._intent("What is Python?") == "general"


def _chunk(repository, path):
    return {
        "code": "def run_rag_pipeline(): return 'answer'",
        "metadata": {
            "repository": repository,
            "file_path": path,
            "name": "run_rag_pipeline",
            "type": "function",
            "start_line": 1,
            "end_line": 1,
        },
        "distance": 0.1,
        "semantic_similarity": 90.0,
        "similarity": 90.0,
        "admission_score": 90.0,
        "ranking_score": 90.0,
        "source_origin": "vector",
    }


def test_universal_uses_targeted_evidence_for_startup_question(tmp_path, monkeypatch):
    repo = _make_repo(tmp_path)
    monkeypatch.setattr(router, "get_repository_path", lambda _name: str(repo))
    monkeypatch.setattr(universal, "load_repositories", lambda: ["demo"])
    monkeypatch.setattr(universal, "repository_has_chunks", lambda _repository: True)
    monkeypatch.setattr(
        universal, "get_repository_lock", lambda _repository: nullcontext()
    )
    monkeypatch.setattr(
        universal.retriever,
        "search",
        lambda **_kwargs: (_ for _ in ()).throw(
            AssertionError("vector search must not run when targeted evidence exists")
        ),
    )
    monkeypatch.setattr(
        universal, "generate_answer", lambda _question, _context: "Grounded startup answer"
    )

    result = universal.run_universal_query("How does the application start?")

    assert result["result_kind"] == "grounded"
    assert result["repository"] == "demo"
    assert result["answer"] == "Grounded startup answer"
    files = [source["metadata"]["file_path"] for source in result["sources"]]
    assert "src/api/server.py" in files


def test_universal_falls_back_to_vector_search_without_targeted_evidence(tmp_path, monkeypatch):
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setattr(router, "get_repository_path", lambda _name: str(empty))
    monkeypatch.setattr(universal, "load_repositories", lambda: ["repo-a"])
    monkeypatch.setattr(universal, "repository_has_chunks", lambda _repository: True)
    monkeypatch.setattr(
        universal, "get_repository_lock", lambda _repository: nullcontext()
    )
    monkeypatch.setattr(
        universal.retriever,
        "search",
        lambda **_kwargs: {
            "results": [_chunk("repo-a", "src/main.py")],
            "retrieval_time_ms": 4.0,
        },
    )
    monkeypatch.setattr(
        universal, "generate_answer", lambda _question, _context: "Vector grounded answer"
    )

    result = universal.run_universal_query("How does the application start?")

    assert result["result_kind"] == "grounded"
    assert result["answer"] == "Vector grounded answer"
    assert result["sources"][0]["metadata"]["file_path"] == "src/main.py"
