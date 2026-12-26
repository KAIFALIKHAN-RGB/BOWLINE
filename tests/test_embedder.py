import pytest

from src.embeddings import embedder


def test_embedding_model_is_loaded_only_when_an_embedding_is_requested(monkeypatch):
    calls = []

    class MissingModelCache(Exception):
        pass

    def unavailable_model(model_name):
        calls.append(model_name)
        raise MissingModelCache("model is not cached")

    monkeypatch.setattr(embedder, "model", None)
    monkeypatch.setattr(embedder, "_model_status", "not_loaded")
    monkeypatch.setattr(embedder, "SentenceTransformer", unavailable_model)

    assert embedder.get_model_status() == "not_loaded"
    assert calls == []

    with pytest.raises(MissingModelCache, match="not cached"):
        embedder.get_embedding("code")

    assert calls == [embedder.MODEL_NAME]
    assert embedder.get_model_status() == "unavailable"


def test_loaded_embedding_model_preserves_list_output(monkeypatch):
    class FakeModel:
        def encode(self, text):
            assert text == "code"
            return type("Vector", (), {"tolist": lambda self: [0.1, 0.2]})()

    monkeypatch.setattr(embedder, "model", None)
    monkeypatch.setattr(embedder, "_model_status", "not_loaded")
    monkeypatch.setattr(embedder, "SentenceTransformer", lambda name: FakeModel())

    assert embedder.get_embedding("code") == [0.1, 0.2]
    assert embedder.get_model_status() == "loaded"


def test_onnx_backend_uses_chroma_embedding_function(monkeypatch):
    class FakeOnnxModel:
        def __call__(self, input):
            assert input == ["code"]
            return [[0.3, 0.4]]

    monkeypatch.setenv("CODEBASE_EMBEDDING_BACKEND", "onnx")
    monkeypatch.setattr(embedder, "model", None)
    monkeypatch.setattr(embedder, "_onnx_model", FakeOnnxModel())
    monkeypatch.setattr(embedder, "_model_status", "not_loaded")

    assert embedder.get_embedding("code") == [0.3, 0.4]
    assert embedder.get_model_status() == "loaded"
