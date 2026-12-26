import json

import pytest

from src.utils import atomic_json


def test_atomic_json_replaces_existing_file(tmp_path):
    target = tmp_path / "registry.json"
    target.write_text('{"old": true}', encoding="utf-8")

    atomic_json.atomic_write_json(target, {"new": True})

    assert json.loads(target.read_text(encoding="utf-8")) == {"new": True}
    assert list(tmp_path.glob("*.tmp")) == []


def test_atomic_json_preserves_previous_file_when_serialization_fails(
    monkeypatch,
    tmp_path,
):
    target = tmp_path / "registry.json"
    target.write_text('{"old": true}', encoding="utf-8")
    monkeypatch.setattr(
        atomic_json.json,
        "dump",
        lambda *args, **kwargs: (_ for _ in ()).throw(TypeError("cannot serialize")),
    )

    with pytest.raises(TypeError, match="cannot serialize"):
        atomic_json.atomic_write_json(target, {"bad": object()})

    assert target.read_text(encoding="utf-8") == '{"old": true}'
    assert list(tmp_path.iterdir()) == [target]


def test_atomic_json_retries_transient_windows_replace_lock(monkeypatch, tmp_path):
    target = tmp_path / "registry.json"
    target.write_text('{"old": true}', encoding="utf-8")
    real_replace = atomic_json.os.replace
    attempts = 0

    def fail_once(source, destination):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise PermissionError("transient sharing violation")
        real_replace(source, destination)

    monkeypatch.setattr(atomic_json.os, "replace", fail_once)
    monkeypatch.setattr(atomic_json.time, "sleep", lambda delay: None)

    atomic_json.atomic_write_json(target, {"new": True})

    assert attempts == 2
    assert json.loads(target.read_text(encoding="utf-8")) == {"new": True}
