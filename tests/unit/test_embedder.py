"""Tests for embedder module: SequenceMatcher fallback, lazy loading."""

from __future__ import annotations

from unittest.mock import patch

from dexora.server.engines import embedder


class TestEmbedder:
    def setup_method(self) -> None:
        embedder.reset()

    def test_identical_texts(self) -> None:
        with (
            patch.object(embedder, "_load_attempted", False),
            patch("dexora.server.engines.embedder.settings") as mock_s,
        ):
            mock_s.use_embeddings = False
            embedder._load_attempted = False
            embedder._model = None
            score = embedder.text_similarity("hello world", "hello world")
        assert score == 1.0

    def test_empty_texts(self) -> None:
        score = embedder.text_similarity("", "")
        assert score == 1.0

    def test_different_texts(self) -> None:
        embedder.reset()
        with patch("dexora.server.engines.embedder.settings") as mock_s:
            mock_s.use_embeddings = False
            score = embedder.text_similarity("hello", "world")
        assert 0.0 <= score < 1.0

    def test_fallback_when_disabled(self) -> None:
        embedder.reset()
        with patch("dexora.server.engines.embedder.settings") as mock_s:
            mock_s.use_embeddings = False
            model = embedder._load_model()
        assert model is None

    def test_reset(self) -> None:
        embedder._load_attempted = True
        embedder.reset()
        assert embedder._load_attempted is False
        assert embedder._model is None
