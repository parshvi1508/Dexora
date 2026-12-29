"""ML inference engines: XAI attribution, drift detection, complexity routing."""

from dexora.server.engines.drift import DriftDetector, check_drift, compute_baseline
from dexora.server.engines.embedder import text_similarity
from dexora.server.engines.llm_client import (
    BaseLLMClient,
    FallbackClient,
    GroqClient,
    create_client,
)
from dexora.server.engines.router import ClassificationResult, ComplexityClassifier
from dexora.server.engines.xai import (
    AttentionEngine,
    AttributionEngine,
    AttributionOutput,
    MemoryInfluence,
    PerturbationEngine,
    Segment,
    compute_attribution,
    compute_counterfactual,
    compute_memory_influence,
    get_engine,
)

__all__ = [
    "AttributionEngine",
    "AttributionOutput",
    "AttentionEngine",
    "BaseLLMClient",
    "ClassificationResult",
    "ComplexityClassifier",
    "DriftDetector",
    "FallbackClient",
    "GroqClient",
    "MemoryInfluence",
    "PerturbationEngine",
    "Segment",
    "check_drift",
    "compute_attribution",
    "compute_counterfactual",
    "compute_baseline",
    "compute_memory_influence",
    "create_client",
    "get_engine",
    "text_similarity",
]
