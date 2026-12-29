"""Inference router: complexity classification."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from dexora.server.core.auth import AuthContext, require_admin
from dexora.server.core.errors import soft_endpoint
from dexora.server.engines.router import ComplexityClassifier

router = APIRouter()
_clf: ComplexityClassifier | None = None


def _get_clf() -> ComplexityClassifier:
    global _clf
    if _clf is None:
        _clf = ComplexityClassifier()
    return _clf


@router.get("/router/classify")
@soft_endpoint
async def classify_query(
    text: str = Query(..., min_length=1, max_length=4096),
    _ctx: AuthContext = Depends(require_admin),
) -> dict:
    r = _get_clf().classify(text)
    return {
        "text_length": len(text),
        "complexity_score": r.score,
        "complexity_level": r.level,
        "recommended_model": r.recommended_model,
    }
