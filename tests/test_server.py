import uvicorn

from src.api import server


def test_supported_server_entrypoint_binds_only_to_ipv4_loopback(monkeypatch):
    captured = {}
    monkeypatch.setattr(
        uvicorn,
        "run",
        lambda app, **kwargs: captured.update(app=app, **kwargs),
    )

    server.main()

    assert captured["app"] == "src.api.app:app"
    assert captured["host"] == "127.0.0.1"
    assert captured["port"] == 8000
    assert captured["reload"] is False
