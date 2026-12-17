# Incident Response Playbook for AI Systems

## Severity Levels

### P1 - Critical
- Model producing harmful or biased outputs in production
- Data pipeline breach exposing PII
- Complete model inference failure (>5min downtime)
- Response time: Immediate (within 15 minutes)
- Escalation: VP Engineering + Legal + Comms

### P2 - High
- Drift detection alert with KL divergence > 0.5
- Attribution scores showing unexpected input weighting
- Model latency exceeding SLA (p99 > 2s)
- Response time: Within 1 hour
- Escalation: On-call SRE + ML team lead

### P3 - Medium
- Gradual performance degradation detected
- Minor drift in non-critical model
- Single customer complaint about output quality
- Response time: Within 4 hours
- Escalation: ML team on-call

## Rollback Procedures

### Model Rollback
1. Identify the last known good model version in the registry
2. Update the model serving endpoint to point to previous version
3. Verify rollback with canary traffic (10% for 15 minutes)
4. Monitor attribution scores for the rollback version
5. Document the rollback in the incident channel

### Feature Flag Disable
For feature-flagged model changes:
1. Toggle the feature flag to OFF in the config service
2. Verify the fallback behavior is working
3. Monitor error rates and latency for 30 minutes
4. Keep the flag OFF until root cause is identified

## Post-Incident Review
Every P1 and P2 incident requires a post-mortem within 48 hours.
Template: What happened, timeline, root cause, impact, action items.
Attribution data from Dexora should be included to show which input segments
contributed to the problematic output.

## Communication Templates

### Internal Stakeholders
Subject: [P{level}] AI System Incident - {service_name}
Body: Detected at {time}. Impact: {description}. Current status: {status}.
ETA for resolution: {eta}. Monitoring dashboard: {link}.

### Customer-Facing
If customer-impacting: notify Customer Success within 30 minutes of P1.
Use pre-approved language. Never disclose model architecture details.
