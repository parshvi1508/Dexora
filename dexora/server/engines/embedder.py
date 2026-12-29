"""Optional embedding similarity for XAI attribution.

Uses all-MiniLM-L6-v2 (22MB) if sentence-transformers installed and USE_EMBEDDINGS=true.
Falls back to difflib.SequenceMatcher otherwise.
Lazy-loaded on first call, cached in memory.
"""

from __future__ import annotations

import logging
from difflib import SequenceMatcher
from typing import Any

from dexora.server.core.config import settings

log = logging.getLogger(__name__)

_model = None
_load_attempted = False


def _load_model() -> Any:
    global _model, _load_attempted
    if _load_attempted:
        return _model
    _load_attempted = True
    if not settings.use_embeddings:
        return None
    try:
        from sentence_transformers import SentenceTransformer

        _model = SentenceTransformer("all-MiniLM-L6-v2")
        log.info("embedding model loaded: all-MiniLM-L6-v2")
    except ImportError:
        log.info("sentence-transformers not installed, using SequenceMatcher")
    except Exception as exc:
        log.warning("embedding model load failed: %s", exc)
    return _model


def text_similarity(a: str, b: str) -> float:
    """Semantic similarity between two texts. 0.0 = different, 1.0 = identical."""
    if not a and not b:
        return 1.0
    model = _load_model()
    if model is not None:
        try:
            embeddings = model.encode([a, b], normalize_embeddings=True)
            return float(embeddings[0] @ embeddings[1])
        except Exception:
            log.warning("embedding encode failed, using SequenceMatcher")
    return SequenceMatcher(None, a, b).ratio()


def reset() -> None:
    """Reset lazy-load state (for testing)."""
    global _model, _load_attempted
    _model = None
    _load_attempted = False
