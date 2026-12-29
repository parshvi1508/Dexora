"""Inference router: heuristic complexity classification.

Rule-based features per SPEC 06:
1. Token count (short=simple)
2. Sentence count / structure complexity
3. Reasoning depth keywords (compare, analyze, step by step)
4. Code presence (backticks, function signatures)
5. Multi-hop indicators (first...then...finally)
6. Domain specificity (jargon density)
7. Question count

Scoring: weighted sum → complexity 1-5. <1ms per classify.
"""

from __future__ import annotations

import functools
import logging
import re
from dataclasses import dataclass

log = logging.getLogger(__name__)

_LEVELS = {
    1: ("trivial", "small"),
    2: ("simple", "small"),
    3: ("moderate", "medium"),
    4: ("complex", "large"),
    5: ("expert", "large"),
}

_REASONING_PATTERNS = [
    r"\bcompare\b.*\b(and|vs|versus)\b",
    r"\bexplain\b.*\b(why|how|difference)\b",
    r"\banalyze\b",
    r"\boptimize\b",
    r"\btrade-?off\b",
    r"\barchitect(ure)?\b",
    r"\bimplement\b",
    r"\bdebug\b",
    r"\bperformance\b",
    r"\bconcurren(t|cy)\b",
    r"\bdistributed\b",
    r"\bscalab(le|ility)\b",
    r"\bstep[- ]by[- ]step\b",
    r"\breason(ing)?\b",
]

_CODE_INDICATORS = [
    r"```",
    r"def\s+\w+\(",
    r"class\s+\w+[:(]",
    r"function\s+\w+\(",
    r"import\s+\w+",
    r"const\s+\w+\s*=",
    r"SELECT\s.*\sFROM\b",  # one \s each: "\s+.*\s+" takes cubic time on a run of spaces
    r"\bfor\s+\w+\s+in\b",
    r"->",
    r"=>",
    r"\{\s*\}",
    r"\w\.\w+\(",
]

_MULTI_HOP = [
    r"\bfirst\b.*\bthen\b",
    r"\bstep\s*\d+\b",
    r"\bfinally\b",
    r"\bafter\s+that\b",
    r"\bnext\b.*\bthen\b",
    r"\bsequentially\b",
]

_JARGON = {
    "kubernetes",
    "microservices",
    "idempotent",
    "serialization",
    "polymorphism",
    "middleware",
    "latency",
    "throughput",
    "sharding",
    "replication",
    "consensus",
    "vectorization",
    "backpropagation",
    "gradient",
    "tokenizer",
    "embedding",
    "convolution",
    "transformer",
    "attention",
    "normalization",
    "deadlock",
    "mutex",
    "semaphore",
    "coroutine",
    "asyncio",
    "concurrency",
    "parallelism",
    "scalability",
    "distributed",
    "microservice",
    "orchestration",
    "containerization",
    "observability",
    "telemetry",
    "idempotency",
    "eventual",
    "consistency",
    "partitioning",
    "quorum",
    "linearizability",
    "mvcc",
    "isolation",
    "raft",
    "paxos",
    "crdt",
    "websocket",
    "grpc",
    "protobuf",
    "kafka",
    "redis",
    "postgresql",
    "elasticsearch",
    "caching",
    "pagination",
    "indexing",
    "b-tree",
    "lsm",
}


@dataclass(frozen=True, slots=True)
class ClassificationResult:
    score: int
    level: str
    recommended_model: str
    features: dict[str, float] | None = None


class ComplexityClassifier:
    __slots__ = ("_reasoning_rx", "_code_rx", "_multi_hop_rx", "_detailed")

    def __init__(self, detailed: bool = False) -> None:
        self._reasoning_rx = [re.compile(p, re.IGNORECASE) for p in _REASONING_PATTERNS]
        self._code_rx = [re.compile(p, re.IGNORECASE) for p in _CODE_INDICATORS]
        self._multi_hop_rx = [re.compile(p, re.IGNORECASE | re.DOTALL) for p in _MULTI_HOP]
        self._detailed = detailed

    @functools.lru_cache(maxsize=1024)
    def classify(self, text: str) -> ClassificationResult:
        features: dict[str, float] = {}
        pts = 0.0

        words = text.split()
        wc = len(words)
        token_score = 2.0 if wc > 100 else (1.0 if wc > 30 else 0.0)
        pts += token_score
        features["token_count"] = token_score

        sentences = [s for s in re.split(r"[.!?]+", text) if s.strip()]
        sent_score = 1.0 if len(sentences) > 5 else 0.0
        pts += sent_score
        features["sentence_count"] = sent_score

        reasoning_hits = sum(1 for p in self._reasoning_rx if p.search(text))
        reasoning_score = 2.0 if reasoning_hits >= 3 else (1.0 if reasoning_hits >= 1 else 0.0)
        pts += reasoning_score
        features["reasoning_depth"] = reasoning_score

        code_hits = sum(1 for p in self._code_rx if p.search(text))
        code_score = 2.0 if code_hits >= 3 else (1.0 if code_hits >= 1 else 0.0)
        pts += code_score
        features["code_presence"] = code_score

        multi_hop_hits = sum(len(p.findall(text)) for p in self._multi_hop_rx)
        hop_score = (
            1.5
            if multi_hop_hits >= 3
            else (1.0 if multi_hop_hits >= 2 else (0.5 if multi_hop_hits >= 1 else 0.0))
        )
        pts += hop_score
        features["multi_hop"] = hop_score

        lower_words = {w.lower().strip(".,;:!?()[]{}\"'") for w in words}
        jargon_count = len(lower_words & _JARGON)
        jargon_score = (
            2.0
            if jargon_count >= 4
            else (1.5 if jargon_count >= 3 else (0.5 if jargon_count >= 1 else 0.0))
        )
        pts += jargon_score
        features["domain_specificity"] = jargon_score

        q_count = text.count("?")
        q_score = 1.5 if q_count > 2 else (0.5 if q_count >= 2 else 0.0)
        pts += q_score
        features["question_count"] = q_score

        if wc > 15 and any(
            p in text.lower()
            for p in [
                "how would you",
                "how do you",
                "what are the",
                "compare",
                "tradeoff",
                "trade-off",
                "pros and cons",
            ]
        ):
            design_score = 1.0
        else:
            design_score = 0.0
        pts += design_score
        features["design_question"] = design_score

        if pts <= 0.5:
            s = 1
        elif pts <= 2:
            s = 2
        elif pts <= 4.5:
            s = 3
        elif pts <= 7:
            s = 4
        else:
            s = 5
        lv, model = _LEVELS[s]
        log.debug(
            "classify: score=%d level=%s model=%s words=%d pts=%.1f",
            s,
            lv,
            model,
            wc,
            pts,
        )
        return ClassificationResult(s, lv, model, features if self._detailed else None)

    def classify_detailed(self, text: str) -> ClassificationResult:
        """Always return feature breakdown regardless of detailed flag."""
        old = self._detailed
        self._detailed = True
        self.classify.cache_clear()
        result = self.classify(text)
        self._detailed = old
        self.classify.cache_clear()
        return result
