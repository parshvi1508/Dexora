"""Drift detection: KL divergence on attribution distributions."""

from __future__ import annotations

import logging
import math
import uuid
from datetime import datetime, timezone

import orjson

from dexora.server.core.db import DatabasePool

log = logging.getLogger(__name__)


class DriftDetector:
    __slots__ = ("_threshold",)

    def __init__(self, threshold: float = 0.15) -> None:
        self._threshold = threshold

    def kl_divergence(self, p: list[float], q: list[float]) -> float:
        if len(p) != len(q) or not p:
            return 0.0
        eps = 1e-10
        tp, tq = sum(p) or 1.0, sum(q) or 1.0
        return max(0.0, sum(
            (pi / tp + eps) * math.log((pi / tp + eps) / (qi / tq + eps))
            for pi, qi in zip(p, q)
        ))

    def is_drifting(self, current: list[float], baseline: list[float]) -> tuple[bool, float]:
        kl = self.kl_divergence(current, baseline)
        return kl > self._threshold, kl


def _load_scores(val: object) -> list[float]:
    if isinstance(val, (str, bytes)):
        return orjson.loads(val)
    return val if val else []


async def compute_baseline(db: DatabasePool, agent_name: str, min_samples: int = 50) -> None:
    try:
        rows = await db.fetch(
            """SELECT a.scores FROM attributions a
               JOIN spans s ON a.span_id=s.id JOIN traces t ON s.trace_id=t.id
               WHERE t.agent_name=$1 ORDER BY a.computed_at DESC LIMIT $2""",
            agent_name, min_samples,
        )
        if len(rows) < min_samples:
            log.warning("baseline: %d/%d samples for %s", len(rows), min_samples, agent_name)
            return

        all_scores = [_load_scores(r["scores"]) for r in rows]
        mx = max((len(s) for s in all_scores), default=0)
        if mx == 0:
            return

        avg = [sum(s[i] if i < len(s) else 0.0 for s in all_scores) / len(all_scores) for i in range(mx)]

        await db.execute(
            """INSERT INTO drift_baselines (id,agent_name,attribution_distribution,sample_count)
               VALUES ($1,$2,$3,$4)
               ON CONFLICT (agent_name) DO UPDATE SET
                 attribution_distribution=EXCLUDED.attribution_distribution,
                 sample_count=EXCLUDED.sample_count, computed_at=now()""",
            uuid.uuid4(), agent_name,
            orjson.dumps({"distribution": avg, "length": mx}).decode(), len(all_scores),
        )
        log.info("baseline %s: %d samples, %d dims", agent_name, len(all_scores), mx)
    except Exception as exc:
        log.error("baseline computation failed for %s: %s", agent_name, exc)


async def check_drift(db: DatabasePool, agent_name: str, current_scores: list[float], threshold: float = 0.15, redis: object | None = None) -> tuple[bool, float]:
    try:
        row = await db.fetchrow("SELECT attribution_distribution FROM drift_baselines WHERE agent_name=$1", agent_name)
        if not row:
            return False, 0.0

        dist = orjson.loads(row["attribution_distribution"]) if isinstance(row["attribution_distribution"], (str, bytes)) else row["attribution_distribution"]
        baseline = dist.get("distribution", [])
        det = DriftDetector(threshold)
        drifting, kl = det.is_drifting(current_scores, baseline)

        if drifting:
            alert_id = uuid.uuid4()
            await db.execute(
                "INSERT INTO drift_alerts (id,agent_name,kl_divergence,threshold,details) VALUES ($1,$2,$3,$4,$5)",
                alert_id, agent_name, kl, threshold,
                orjson.dumps({"current_len": len(current_scores), "baseline_len": len(baseline)}).decode(),
            )
            log.warning("drift %s: KL=%.4f > %.4f", agent_name, kl, threshold)
            if redis is not None:
                try:
                    await redis.publish("drift:alert", {
                        "agent_name": agent_name,
                        "kl_divergence": round(kl, 4),
                        "threshold": threshold,
                        "triggered_at": datetime.now(timezone.utc).isoformat(),
                    })
                except Exception:
                    log.debug("drift:alert publish failed for %s", agent_name)
        return drifting, kl
    except Exception as exc:
        log.error("drift check failed for %s: %s", agent_name, exc)
        return False, 0.0
