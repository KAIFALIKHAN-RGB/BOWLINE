from unittest.mock import patch

import uvicorn
from fastapi.testclient import TestClient

from src.api import app as app_module
from src.api import server
from src.api.rate_limit import SlidingWindowRateLimiter, client_address

app = app_module.app


def _fresh_limiters(monkeypatch):
    monkeypatch.setattr(app_module, "query_rate_limiter", SlidingWindowRateLimiter())
    monkeypatch.setattr(app_module, "import_rate_limiter", SlidingWindowRateLimiter())


def test_public_mode_allows_non_loopback_clients(monkeypatch):
    monkeypatch.setenv("CODEBASE_PUBLIC_MODE", "true")
    remote_client = TestClient(
        app,
        base_url="https://demo.onrender.com",
        client=("192.0.2.10", 50000),
        headers={"X-Forwarded-For": "192.0.2.10"},
    )

    response = remote_client.get("/")

    assert response.status_code == 200


def test_public_mode_disables_local_indexing_and_deletion(monkeypatch):
    monkeypatch.setenv("CODEBASE_PUBLIC_MODE", "true")
    _fresh_limiters(monkeypatch)

    index_response = TestClient(app).post("/index", json={"repo_path": "."})
    delete_response = TestClient(app).delete("/repositories/sample_repo")

    assert index_response.status_code == 403
    assert delete_response.status_code == 403


def test_public_mode_disables_agent_mode(monkeypatch):
    monkeypatch.setenv("CODEBASE_PUBLIC_MODE", "true")
    _fresh_limiters(monkeypatch)

    response = TestClient(app).post(
        "/query",
        json={"query": "What does this do?", "repository": "missing", "agent": True},
    )

    assert response.status_code == 400


def test_public_mode_rate_limits_questions_per_visitor(monkeypatch):
    monkeypatch.setenv("CODEBASE_PUBLIC_MODE", "true")
    monkeypatch.setenv("CODEBASE_RATE_LIMIT_PER_MINUTE", "2")
    _fresh_limiters(monkeypatch)
    client = TestClient(app, client=("198.51.100.7", 50000))

    first = client.post("/query", json={"query": "Hello", "repository": "missing"})
    second = client.post("/query", json={"query": "Hello", "repository": "missing"})
    third = client.post("/query", json={"query": "Hello", "repository": "missing"})

    assert first.status_code == 404
    assert second.status_code == 404
    assert third.status_code == 429
    assert third.headers["Retry-After"] == "60"


def test_public_mode_allows_only_one_repository_import_at_a_time(monkeypatch):
    monkeypatch.setenv("CODEBASE_PUBLIC_MODE", "true")
    _fresh_limiters(monkeypatch)

    with patch.object(
        app_module,
        "list_index_statuses",
        return_value={"some-repo": "cloning"},
    ):
        response = TestClient(app).post(
            "/repositories/import",
            json={"url": "https://github.com/owner/repository"},
        )

    assert response.status_code == 429
    assert "import is already in progress" in response.json()["detail"]


def test_public_server_binds_to_host_interface_and_port(monkeypatch):
    captured = {}
    monkeypatch.setenv("CODEBASE_PUBLIC_MODE", "true")
    monkeypatch.setenv("PORT", "10000")
    monkeypatch.setattr(
        uvicorn,
        "run",
        lambda app, **kwargs: captured.update(app=app, **kwargs),
    )

    server.main()

    assert captured["host"] == "0.0.0.0"
    assert captured["port"] == 10000
    assert captured["reload"] is False


def test_rate_limit_uses_proxy_appended_client_address():
    class FakeRequest:
        headers = {"x-forwarded-for": "203.0.113.9, 198.51.100.7"}
        client = None

    assert client_address(FakeRequest()) == "198.51.100.7"
