import importlib

import pytest
from fastapi import HTTPException

from src.api.repository_intelligence import repository_symbol_suggestions


api = importlib.import_module("src.api.repository_intelligence")


def test_repository_suggestions_use_indexed_symbols_and_file_paths(monkeypatch):
    monkeypatch.setattr(api, "load_repositories", lambda: ["demo"])
    monkeypatch.setattr(api, "get_repository_chunk_metadata", lambda _repo, limit: [
        {"repository": "demo", "name": "load_config", "file_path": "src/config.py"},
        {"repository": "demo", "name": "load_config", "file_path": "src/config.py"},
        {"repository": "demo", "name": "Settings", "file_path": "src/settings.py"},
        {"repository": "demo", "name": "module", "file_path": "src/other.py"},
        {"repository": "other", "name": "not_owned", "file_path": "other.py"},
    ])

    result = repository_symbol_suggestions("demo")

    assert result["repository"] == "demo"
    assert result["suggestions"] == [
        {
            "symbol": "Settings",
            "file_path": "src/settings.py",
            "prompt": "Where is Settings implemented?",
        },
        {
            "symbol": "load_config",
            "file_path": "src/config.py",
            "prompt": "Where is load_config implemented?",
        },
    ]


def test_repository_suggestions_reject_unregistered_repository(monkeypatch):
    monkeypatch.setattr(api, "load_repositories", lambda: [])

    with pytest.raises(HTTPException) as error:
        repository_symbol_suggestions("unknown")

    assert error.value.status_code == 404


def test_repository_suggestions_report_index_storage_errors(monkeypatch):
    monkeypatch.setattr(api, "load_repositories", lambda: ["demo"])
    monkeypatch.setattr(
        api,
        "get_repository_chunk_metadata",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("storage down")),
    )

    with pytest.raises(HTTPException) as error:
        repository_symbol_suggestions("demo")

    assert error.value.status_code == 503
    assert error.value.detail == "Repository index is temporarily unavailable."
