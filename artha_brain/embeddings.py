"""Local text embeddings with intfloat/multilingual-e5-small (CPU).

E5 models are trained with role prefixes: documents must be embedded as "passage: ..."
and questions as "query: ...". Mixing them up silently lowers retrieval quality,
so callers use embed_passages / embed_query and never add prefixes themselves.
"""

from __future__ import annotations

import threading
from functools import lru_cache

import numpy as np

from artha_brain.config import get_settings


class Embedder:
    def __init__(self, model_name: str, dimensions: int, max_tokens: int,
                 query_prefix: str, passage_prefix: str) -> None:
        self.model_name = model_name
        self.dimensions = dimensions
        self.max_tokens = max_tokens
        self.query_prefix = query_prefix
        self.passage_prefix = passage_prefix
        self._model = None
        self._lock = threading.Lock()

    @property
    def model(self):
        # Loaded on first use: importing torch and the model takes a few seconds and ~500 MB RAM.
        if self._model is None:
            with self._lock:
                if self._model is None:
                    from sentence_transformers import SentenceTransformer

                    model = SentenceTransformer(self.model_name, device="cpu")
                    model.max_seq_length = self.max_tokens
                    dim = model.get_sentence_embedding_dimension()
                    if dim != self.dimensions:
                        raise ValueError(
                            f"{self.model_name} returns {dim} dimensions, settings.yaml says "
                            f"{self.dimensions}; the chunks.embedding column must match."
                        )
                    self._model = model
        return self._model

    def count_tokens(self, text: str) -> int:
        """Token count as the embedding model sees it (prefix included)."""
        return len(self.model.tokenizer.encode(self.passage_prefix + text, add_special_tokens=True))

    def _encode(self, texts: list[str], batch_size: int) -> np.ndarray:
        vectors = self.model.encode(
            texts,
            batch_size=batch_size,
            normalize_embeddings=True,   # unit length: cosine distance == 1 - dot product
            convert_to_numpy=True,
            show_progress_bar=False,
        )
        return vectors.astype(np.float32)

    def embed_passages(self, texts: list[str], batch_size: int = 16) -> np.ndarray:
        return self._encode([self.passage_prefix + t for t in texts], batch_size)

    def embed_query(self, text: str) -> np.ndarray:
        return self._encode([self.query_prefix + text], batch_size=1)[0]


@lru_cache(maxsize=1)
def get_embedder() -> Embedder:
    cfg = get_settings().embedding
    return Embedder(
        model_name=cfg["model"],
        dimensions=cfg["dimensions"],
        max_tokens=cfg["max_tokens"],
        query_prefix=cfg["query_prefix"],
        passage_prefix=cfg["passage_prefix"],
    )
