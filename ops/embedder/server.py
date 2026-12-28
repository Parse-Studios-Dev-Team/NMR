"""TEI-compatible MiniLM embedder.

The Mac lab sets MODEL_DIR to a mounted snapshot and this process loads that
directory offline. A stranger install leaves MODEL_DIR unset. The model is
downloaded on first use. A download failure stays in /health as a clear
message and does not crash the process.
"""

import os
import threading

_MODEL_DIR = os.environ.get("MODEL_DIR", "").strip()
if _MODEL_DIR:
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
else:
    os.environ.setdefault("HF_HOME", "/tmp/hf")

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sentence_transformers import SentenceTransformer

MODEL_ID = os.environ.get("MODEL_ID", "sentence-transformers/all-MiniLM-L6-v2")
app = FastAPI()

_lock = threading.Lock()
_model: SentenceTransformer | None = None
_error: str | None = None

if _MODEL_DIR:
    _model = SentenceTransformer(_MODEL_DIR, device="cpu", local_files_only=True)


def _load() -> None:
    global _model, _error
    if _MODEL_DIR:
        return
    try:
        loaded = SentenceTransformer(MODEL_ID, device="cpu", local_files_only=False)
    except Exception as exc:
        with _lock:
            _error = f"embedding model unavailable: {type(exc).__name__}"
        return
    with _lock:
        _model = loaded
        _error = None


if not _MODEL_DIR:
    threading.Thread(target=_load, name="embedder-model", daemon=True).start()


class EmbedRequest(BaseModel):
    inputs: list[str] | str
    normalize: bool = True


@app.get("/health")
def health():
    if _model is not None:
        return {"ok": True}
    if _error:
        return {"ok": False, "detail": _error}
    return {"ok": False, "detail": "embedding model is downloading"}


@app.get("/info")
def info():
    if _model is None:
        return {"ok": False, "detail": _error or "embedding model is downloading"}
    return {"model_id": MODEL_ID, "dim": _model.get_sentence_embedding_dimension()}


@app.post("/embed")
def embed(req: EmbedRequest):
    if _model is None:
        return JSONResponse(
            status_code=503,
            content={"detail": _error or "embedding model is downloading"},
        )
    texts = [req.inputs] if isinstance(req.inputs, str) else req.inputs
    vecs = _model.encode(
        texts, normalize_embeddings=req.normalize, batch_size=64, show_progress_bar=False
    )
    return [[float(x) for x in row] for row in vecs]
