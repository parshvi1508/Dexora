"""Drift detection: KL divergence on attribution distributions.

Spans have different segment counts, so score vectors are first turned into histograms of
attribution mass by relative position in the input. A KL of None means "not measured", which is
not the same as "no drift".
"""

from __future__ import annotations

import logging
import math
import uuid
from datetime import UTC, datetime

import orjson

from dexora.server.core.auth import DEFAULT_TENANT
from dexora.server.core.db import DatabasePool
from dexora.server.core.jsonsafe import loads
from dexora.server.core.redis import RedisClient

log = logging.getLogger(__name__)

BASELINE_BINS = 60  # divisible by most segment counts, so re-binning stays exact
MAX_COMPARE_BINS = 12


def rebin(scores: list[float], bins: int) -> list[float]:
    """Spread scores over `bins` equal slices of the input, keeping the total mass."""
    n, out = len(scores), [0.0] * bins
    for i, score in enumerate(scores):
        lo, hi = i * bins, (i + 1) * bins  # segment i covers [lo, hi) in units of 1/(n*bins)
        for b in range(lo // n, (hi - 1) // n + 1):
            out[b] += score * (min(hi, (b + 1) * n) - max(lo, b * n)) / bins
    return out


class DriftDetector:
    __slots__ = ("_threshold",)

    def __init__(self, threshold: float = 0.15) -> None:
        self._threshold = threshold

    def kl_divergence(self, p: list[float], q: list[float]) -> float | None:
        """KL(p || q), or None when the two cannot be compared."""
        if not p or not q or sum(p) <= 0 or sum(q) <= 0:
            return None
        if len(p) != len(q):
            bins = min(len(p), len(q), MAX_COMPARE_BINS)
            if bins < 2:
                return None
            p, q = rebin(p, bins), rebin(q, bins)
        eps = 1e-10
        tp, tq = sum(p), sum(q)
        return max(
            0.0,
            sum(
                (pi / tp + eps) * math.log((pi / tp + eps) / (qi / tq + eps))
                for pi, qi in zip(p, q)
            ),
        )

    def is_drifting(
        self, current: list[float], baseline: list[float]
    ) -> tuple[bool, float | None]:
        kl = self.kl_divergence(current, baseline)
        return kl is not None and kl > self._threshold, kl


async def compute_baseline(
    db: DatabasePool, agent_name: str, min_samples: int = 50, tenant_id: str = DEFAULT_TENANT
) -> None:
    try:
        rows = await db.fetch(
            """SELECT a.scores FROM attributions a
               JOIN spans s ON a.span_id=s.id JOIN traces t ON s.trace_id=t.id
               WHERE t.agent_name=$1 AND t.tenant_id=$3
               ORDER BY a.computed_at DESC LIMIT $2""",
            agent_name,
            min_samples,
            tenant_id,
        )
        # A vector with no mass has no signal to average.
        all_scores = [s for s in ((loads(r["scores"]) or []) for r in rows) if sum(s) > 0]
        if len(all_scores) < min_samples:
            log.warning("baseline: %d/%d samples for %s", len(all_scores), min_samples, agent_name)
            return

        hists = [rebin([x / sum(s) for x in s], BASELINE_BINS) for s in all_scores]
        avg = [sum(col) / len(hists) for col in zip(*hists)]

        await db.execute(
            """INSERT INTO drift_baselines
               (id,agent_name,attribution_distribution,sample_count,tenant_id)
               VALUES ($1,$2,$3,$4,$5)
               ON CONFLICT (tenant_id, agent_name) DO UPDATE SET
                 attribution_distribution=EXCLUDED.attribution_distribution,
                 sample_count=EXCLUDED.sample_count, computed_at=now()""",
            uuid.uuid4(),
            agent_name,
            orjson.dumps({"distribution": avg, "length": BASELINE_BINS}).decode(),
            len(all_scores),
            tenant_id,
        )
        log.info("baseline %s: %d samples, %d dims", agent_name, len(all_scores), BASELINE_BINS)
    except Exception as exc:
        log.error("baseline computation failed for %s: %s", agent_name, exc)


async def check_drift(
    db: DatabasePool,
    agent_name: str,
    current_scores: list[float],
    threshold: float = 0.15,
    redis: RedisClient | None = None,
    tenant_id: str = DEFAULT_TENANT,
) -> tuple[bool, float | None]:
    """Returns (drifting, kl). kl is None when drift was not measured."""
    try:
        row = await db.fetchrow(
            """SELECT attribution_distribution FROM drift_baselines
               WHERE agent_name=$1 AND tenant_id=$2""",
            agent_name,
            tenant_id,
        )
        if not row:
            return False, None

        dist = loads(row["attribution_distribution"])
        baseline = dist.get("distribution", [])
        det = DriftDetector(threshold)
        _, kl = det.is_drifting(current_scores, baseline)

        if kl is None:
            log.warning("drift not measured for %s: scores are not comparable", agent_name)
        drifting = kl is not None and kl > threshold
        if kl is not None and drifting:
            alert_id = uuid.uuid4()
            await db.execute(
                """INSERT INTO drift_alerts
                   (id,agent_name,kl_divergence,threshold,details,tenant_id)
                   VALUES ($1,$2,$3,$4,$5,$6)""",
                alert_id,
                agent_name,
                kl,
                threshold,
                orjson.dumps(
                    {"current_len": len(current_scores), "baseline_len": len(baseline)}
                ).decode(),
                tenant_id,
            )
            log.warning("drift %s: KL=%.4f > %.4f", agent_name, kl, threshold)
            if redis is not None:
                try:
                    await redis.publish(
                        "drift:alert",
                        {
                            "tenant_id": tenant_id,
                            "agent_name": agent_name,
                            "kl_divergence": round(kl, 4),
                            "threshold": threshold,
                            "triggered_at": datetime.now(UTC).isoformat(),
                        },
                    )
                except Exception:
                    log.debug("drift:alert publish failed for %s", agent_name)
        return drifting, kl
    except Exception as exc:
        log.error("drift check failed for %s: %s", agent_name, exc)
        return False, None
