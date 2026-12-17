# ADR-021: Rule-Based Router Over Trained ML Classifier

## Context
Inference router classifies query complexity to route to cheapest capable model. Options: trained ML classifier (needs labeled data + serving) or rule-based heuristics.

## Decision
Rule-based complexity classifier with 7 weighted features.

## Rationale
- **Transparent**: Every routing decision explainable. Can show which features triggered which score
- **No training data**: Rule-based needs zero labeled examples. ML classifier needs 1000+
- **Fast**: <1ms per classification via regex + word counts. LRU cached
- **No serving overhead**: No model to load, no inference latency. Runs in-process
- **Upgrade path documented**: Log all (prompt, score, decision, outcome) tuples. After 1000+ labeled examples, train logistic regression. A/B test against rule-based

## Features
1. Token count (short=simple)
2. Sentence count / structure
3. Reasoning depth keywords (compare, analyze, step by step)
4. Code presence (backticks, function signatures, SQL)
5. Multi-hop indicators (first...then...finally)
6. Domain specificity (jargon density against known technical terms)
7. Question count

## Scoring
Weighted sum → divided by 2 + 1 → clamped to 1-5. Maps to model tier (small/medium/large).

| Gain | Cost |
|------|------|
| Transparent, no training | Less accurate than trained model |
| <1ms, cached | Manual feature engineering |
| Zero dependencies | May miss novel complexity patterns |
| Deterministic | Feature weights are heuristic |
