"""Drift: does an agent still behave as in its baseline?

Two distributions are compared. "tools": which tools its runs call, which costs nothing to know.
"causes": which kind of prompt part changed its decisions, known only for explained steps.

A small sample always differs a little from its baseline. So an alert needs a KL divergence above
the threshold and a G-test that chance would pass once in a thousand times.
A KL of None means "not measured", which is not the same as "no drift".
"""

from __future__ import annotations

import logging
import math
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

import orjson

from dexora.server.core.auth import DEFAULT_TENANT
from dexora.server.core.db import DatabasePool
from dexora.server.core.jsonsafe import loads

log = logging.getLogger(__name__)

WINDOW = 20  # latest runs that are compared with the baseline
MIN_WINDOW = 10
MIN_CAUSES = 10
NO_TOOL = "(no tool)"
Distribution = dict[str, float]
Notify = Callable[[str, dict], Awaitable[None]]


def kl_divergence(
    current: Distribution, baseline: Distribution, baseline_runs: int = 0
) -> float | None:
    """KL(current || baseline) in nats, or None when one of them is empty.

    Half a run is added to every baseline category, or one new tool would count as infinite.
    """
    total_c, total_b = sum(current.values()), sum(baseline.values())
    if total_c <= 0 or total_b <= 0:
        return None
    keys = current.keys() | baseline.keys()
    n = max(baseline_runs, 1)
    smooth = {k: (n * baseline.get(k, 0.0) / total_b + 0.5) / (n + 0.5 * len(keys)) for k in keys}
    return max(
        0.0,
        sum(
            (v / total_c) * math.log(v / total_c / smooth[k]) for k, v in current.items() if v > 0
        ),
    )


def g_test(a: Distribution, n_a: int, b: Distribution, n_b: int) -> bool:
    """Whether two samples differ more than chance explains (0.1% level)."""
    total_a, total_b = sum(a.values()), sum(b.values())
    if not n_a or not n_b or total_a <= 0 or total_b <= 0:
        return False
    keys = a.keys() | b.keys()
    g = 0.0
    for k in keys:
        in_a, in_b = n_a * a.get(k, 0.0) / total_a, n_b * b.get(k, 0.0) / total_b
        pooled = (in_a + in_b) / (n_a + n_b)
        for seen, n in ((in_a, n_a), (in_b, n_b)):
            if seen > 0:
                g += 2 * seen * math.log(seen / (n * pooled))
    df = len(keys) - 1
    if df < 1:
        return False
    # Chi-square quantile, Wilson-Hilferty approximation. 3.09 is the normal 99.9% quantile.
    return g > df * (1 - 2 / (9 * df) + 3.09 * math.sqrt(2 / (9 * df))) ** 3


async def _tools(
    db: DatabasePool, agent: str, tenant: str, limit: int, since: datetime | None
) -> tuple[Distribution, int]:
    """Every run has weight 1, shared by the tools it called."""
    rows = await db.fetch(
        """WITH runs AS (
             SELECT id FROM traces
             WHERE tenant_id=$1 AND agent_name=$2 AND status<>'running'
               AND ($4::timestamptz IS NULL OR started_at > $4)
             ORDER BY started_at DESC LIMIT $3)
           SELECT r.id, s.name, COUNT(s.id) AS calls
           FROM runs r LEFT JOIN spans s ON s.trace_id=r.id AND s.span_type='tool_call'
           GROUP BY r.id, s.name""",
        tenant,
        agent,
        limit,
        since,
    )
    calls: dict[Any, int] = {}
    for r in rows:
        calls[r["id"]] = calls.get(r["id"], 0) + r["calls"]
    found: Distribution = {}
    for r in rows:
        name, share = (r["name"], r["calls"] / calls[r["id"]]) if r["name"] else (NO_TOOL, 1.0)
        found[name] = found.get(name, 0.0) + share
    return found, len(calls)


async def _causes(
    db: DatabasePool, agent: str, tenant: str, limit: int, since: datetime | None
) -> tuple[Distribution, int]:
    """Every explained step has weight 1, shared by the kinds of parts that changed it."""
    rows = await db.fetch(
        """SELECT DISTINCT ON (s.started_at, s.id) a.input_segments, a.scores
           FROM attributions a JOIN spans s ON a.span_id=s.id JOIN traces t ON s.trace_id=t.id
           WHERE t.tenant_id=$1 AND t.agent_name=$2 AND a.details->>'status'='ok'
             AND ($4::timestamptz IS NULL OR t.started_at > $4)
           ORDER BY s.started_at DESC, s.id, a.computed_at DESC LIMIT $3""",
        tenant,
        agent,
        limit,
        since,
    )
    found: Distribution = {}
    used = 0
    for r in rows:
        scores = loads(r["scores"]) or []
        total = sum(scores)
        if total <= 0:
            continue
        used += 1
        for part, score in zip(loads(r["input_segments"]) or [], scores):
            kind = part.get("kind") or "other"
            found[kind] = found.get(kind, 0.0) + score / total
    return found, used


SIGNALS = {"tools": _tools, "causes": _causes}


async def compute_baseline(
    db: DatabasePool, agent_name: str, min_samples: int = 20, tenant_id: str = DEFAULT_TENANT
) -> bool:
    """Take the latest runs as normal. False when there are too few of them."""
    signals = {}
    for name, read in SIGNALS.items():
        dist, n = await read(db, agent_name, tenant_id, min_samples, None)
        if n >= (min_samples if name == "tools" else MIN_CAUSES):
            signals[name] = {"distribution": dist, "runs": n}
    if "tools" not in signals:
        return False
    await db.execute(
        """INSERT INTO drift_baselines
           (id,agent_name,attribution_distribution,sample_count,tenant_id)
           VALUES ($1,$2,$3,$4,$5)
           ON CONFLICT (tenant_id, agent_name) DO UPDATE SET
             attribution_distribution=EXCLUDED.attribution_distribution,
             sample_count=EXCLUDED.sample_count, computed_at=now()""",
        uuid.uuid4(),
        agent_name,
        orjson.dumps({"signals": signals}).decode(),
        signals["tools"]["runs"],
        tenant_id,
    )
    await db.execute(
        """UPDATE drift_alerts SET resolved_at=now()
           WHERE agent_name=$1 AND tenant_id=$2 AND resolved_at IS NULL""",
        agent_name,
        tenant_id,
    )
    log.info("baseline %s: %d runs, signals=%s", agent_name, signals["tools"]["runs"], [*signals])
    return True


async def measure(
    db: DatabasePool, agent_name: str, threshold: float, tenant_id: str = DEFAULT_TENANT
) -> list[dict[str, Any]]:
    """Every signal of the baseline against the runs since. Empty without a baseline."""
    row = await db.fetchrow(
        """SELECT attribution_distribution, computed_at FROM drift_baselines
           WHERE agent_name=$1 AND tenant_id=$2""",
        agent_name,
        tenant_id,
    )
    if not row:
        return []
    stored = (loads(row["attribution_distribution"]) or {}).get("signals")
    results = []
    for name, base in (stored or {}).items():
        if name not in SIGNALS:
            continue
        current, runs = await SIGNALS[name](db, agent_name, tenant_id, WINDOW, row["computed_at"])
        enough = runs >= MIN_WINDOW
        before = base["distribution"]
        kl = kl_divergence(current, before, base["runs"]) if enough else None
        results.append(
            {
                "signal": name,
                "baseline": before,
                "baseline_runs": base["runs"],
                "current": current,
                "current_runs": runs,
                "runs_needed": MIN_WINDOW,
                "kl_divergence": kl,
                "drifting": kl is not None
                and kl > threshold
                and g_test(current, runs, before, base["runs"]),
            }
        )
    return results


async def check_drift(
    db: DatabasePool,
    agent_name: str,
    threshold: float = 0.15,
    tenant_id: str = DEFAULT_TENANT,
    notify: Notify | None = None,
) -> list[dict[str, Any]]:
    """Measure, then open one alert per drifting signal and close those that are over."""
    signals = await measure(db, agent_name, threshold, tenant_id)
    for s in signals:
        if s["kl_divergence"] is None:
            continue
        if not s["drifting"]:
            await db.execute(
                """UPDATE drift_alerts SET resolved_at=now()
                   WHERE agent_name=$1 AND tenant_id=$2 AND resolved_at IS NULL
                     AND details->>'signal'=$3""",
                agent_name,
                tenant_id,
                s["signal"],
            )
            continue
        details = {k: s[k] for k in ("signal", "baseline", "current", "current_runs")}
        opened = await db.fetchval(
            """INSERT INTO drift_alerts (id,agent_name,kl_divergence,threshold,details,tenant_id)
               SELECT $1::uuid,$2::text,$3::float,$4::float,$5::jsonb,$6::text
               WHERE NOT EXISTS (SELECT 1 FROM drift_alerts
                 WHERE agent_name=$2 AND tenant_id=$6 AND resolved_at IS NULL
                   AND details->>'signal'=$7::text)
               RETURNING id""",
            uuid.uuid4(),
            agent_name,
            s["kl_divergence"],
            threshold,
            orjson.dumps(details).decode(),
            tenant_id,
            s["signal"],
        )
        if opened:
            log.warning("drift %s/%s: KL=%.3f", agent_name, s["signal"], s["kl_divergence"])
            if notify:
                await notify(
                    "drift:alert",
                    {
                        "tenant_id": tenant_id,
                        "agent_name": agent_name,
                        "signal": s["signal"],
                        "kl_divergence": round(s["kl_divergence"], 4),
                    },
                )
    return signals
