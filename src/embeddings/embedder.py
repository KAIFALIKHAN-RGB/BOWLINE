import os

MODEL_NAME = "all-MiniLM-L6-v2"
EMBEDDING_BACKEND_ENV = "CODEBASE_EMBEDDING_BACKEND"
ONNX_BACKEND = "onnx"

try:
    from sentence_transformers import SentenceTransformer
except ImportError:  # Deployment images can use the lighter ONNX backend.
    SentenceTransformer = None

model = None
_onnx_model = None
_model_status = "not_loaded"


def _backend():
    return os.environ.get(EMBEDDING_BACKEND_ENV, "sentence_transformers").strip().lower()


def get_model():
    """Load the embedding model on first use rather than during app import."""
    global model, _onnx_model, _model_status

    if _backend() == ONNX_BACKEND:
        if _onnx_model is None:
            try:
                from chromadb.utils.embedding_functions import ONNXMiniLM_L6_V2

                _onnx_model = ONNXMiniLM_L6_V2()
            except Exception:
                _model_status = "unavailable"
                raise
            _model_status = "loaded"
        return _onnx_model

    if model is None:
        try:
            if SentenceTransformer is None:
                raise ImportError("sentence-transformers is not installed.")
            model = SentenceTransformer(MODEL_NAME)
        except Exception:
            _model_status = "unavailable"
            raise
        _model_status = "loaded"
    return model


def is_model_loaded():
    return model is not None or _onnx_model is not None


def get_model_status():
    return "loaded" if is_model_loaded() else _model_status


def get_embedding(text: str):
    """Convert text into a dense vector embedding."""
    loaded_model = get_model()
    if _backend() == ONNX_BACKEND:
        embeddings = loaded_model(input=[text])
        return [float(value) for value in embeddings[0]]
    return loaded_model.encode(text).tolist()


def get_embeddings(texts):
    """Encode a bounded batch in input order."""
    if not texts:
        return []
    encoder = get_model()
    vectors = (encoder(input=texts) if _backend() == ONNX_BACKEND
               else encoder.encode(texts, show_progress_bar=False))
    if len(vectors) != len(texts):
        raise ValueError("Embedding count does not match chunk count.")
    return vectors
