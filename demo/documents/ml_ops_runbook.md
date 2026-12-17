# ML Operations Runbook

## Model Monitoring

### Drift Detection
Dexora monitors agent behavior using KL divergence between current output distributions
and established baselines. Baselines are computed from the first 50 traces after deployment.

Thresholds:
- KL divergence < 0.1: Normal behavior
- KL divergence 0.1-0.3: Warning. Investigate input distribution changes.
- KL divergence 0.3-0.5: Alert. Check for data pipeline issues.
- KL divergence > 0.5: Critical. Consider rollback.

### Attribution Monitoring
Attribution scores reveal which input segments influence model decisions.
Unexpected attribution patterns indicate:
- Prompt injection attempts (high score on user input, low on system prompt)
- Context poisoning (retrieval returning adversarial documents)
- System prompt degradation (model ignoring instructions over time)

## Scaling Guidelines

### Horizontal Scaling
- API servers: Scale based on request rate. Target: p99 latency < 500ms.
- PostgreSQL: Read replicas for query-heavy workloads. Write primary for ingestion.
- Redis: Cluster mode for high-throughput caching. Sentinel for HA.

### GPU Resource Management
- Attention extraction: Batch process during off-peak hours
- Use spot instances for batch attribution (up to 70% cost savings)
- Reserve capacity for real-time perturbation attribution

## Data Retention
- Traces: 90 days hot storage, 1 year cold storage
- Attributions: 180 days (tied to trace lifecycle)
- Drift baselines: Retained indefinitely
- Audit logs: 2 years minimum (compliance requirement)

## Backup Strategy
- PostgreSQL: Continuous WAL archiving + daily base backups
- Redis: RDB snapshots every 15 minutes + AOF for point-in-time recovery
- Model artifacts: Versioned in model registry (never delete)

## Cost Optimization
- Use Kaggle free tier (30 hrs/week) for batch attention extraction
- Groq free tier for real-time perturbation attribution
- Reserved instances for production API servers
- Spot instances for batch processing jobs
