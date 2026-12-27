from __future__ import annotations

import logging
import os
import threading
from typing import Iterable

import numpy as np

from .config import Config


LOGGER = logging.getLogger("mnemos.embedding")


class EmbeddingService:
    """Lazy local embedding using fastembed + bge-small-zh-v1.5."""

    def __init__(self, config: Config):
        self.config = config
        self._model = None
        self._lock = threading.Lock()
        self._load_failed = False
        self._loaded_once = False

    @property
    def model_name(self) -> str:
        return self.config.embedding_model

    @property
    def enabled(self) -> bool:
        return self.config.embedding_enabled and not self._load_failed

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def status(self) -> dict:
        return {
            "enabled": self.enabled,
            "loaded": self.loaded,
            "model": self.model_name,
            "dim": self.config.embedding_dim,
        }

    def _ensure_model(self):
        if not self.enabled:
            return None
        if self._model is not None:
            return self._model
        with self._lock:
            if self._model is not None:
                return self._model
            try:
                os.environ.setdefault("HF_ENDPOINT", self.config.embedding_hf_endpoint)
                os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
                from fastembed import TextEmbedding

                self.config.embedding_cache_dir.mkdir(parents=True, exist_ok=True)
                self._model = TextEmbedding(
                    model_name=self.config.embedding_model,
                    cache_dir=str(self.config.embedding_cache_dir),
                )
                # Force initialization once so exceptions surface here.
                list(self._model.embed(["初始化"]))
                self._loaded_once = True
                LOGGER.info("Embedding model loaded: %s", self.model_name)
                return self._model
            except Exception:
                self._load_failed = True
                LOGGER.exception("Embedding model unavailable; falling back to FTS-only retrieval")
                return None

    def warmup_async(self) -> None:
        if not self.enabled:
            return
        threading.Thread(target=self._ensure_model, name="mnemos-embedding-warmup", daemon=True).start()

    def embed_documents(self, texts: Iterable[str]) -> list[np.ndarray]:
        values = [str(text) for text in texts if str(text).strip()]
        if not values:
            return []
        model = self._ensure_model()
        if model is None:
            return []
        vectors = [np.asarray(vector, dtype=np.float32) for vector in model.embed(values)]
        return [self._normalize(vector) for vector in vectors]

    def embed_query(self, query: str) -> np.ndarray | None:
        vectors = self.embed_documents([self.config.embedding_query_prefix + query])
        return vectors[0] if vectors else None

    def embed_memory_text(self, summary: str, content: str, entities: list[str] | None = None) -> np.ndarray | None:
        joined = "；".join(
            part
            for part in (summary, content, "、".join(entities or []))
            if part
        )
        vectors = self.embed_documents([joined])
        return vectors[0] if vectors else None

    @staticmethod
    def _normalize(vector: np.ndarray) -> np.ndarray:
        norm = float(np.linalg.norm(vector))
        if norm <= 0:
            return vector
        return (vector / norm).astype(np.float32)

    @staticmethod
    def pack(vector: np.ndarray | None) -> bytes | None:
        if vector is None:
            return None
        return np.asarray(vector, dtype=np.float32).tobytes()

    @staticmethod
    def unpack(blob: bytes | None, dim: int | None = None) -> np.ndarray | None:
        if not blob:
            return None
        vector = np.frombuffer(blob, dtype=np.float32)
        if dim and vector.size != dim:
            return None
        return vector