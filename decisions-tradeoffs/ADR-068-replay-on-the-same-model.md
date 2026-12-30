# ADR-068: Why? repeats the call on the same model

**Status**: Accepted (30 December 2026). Replaces ADR-020. ADR-071 changed when a part is blamed, and ADR-073 removed the older engines.

## Context
The earlier attribution removed words from the prompt, asked a fixed small model, and scored text overlap. That explains the small model, not the agent. It also fell back to plain text overlap when no model answered.

## Decision
The server repeats the recorded call on the recorded model, without one part at a time, and compares decisions (tool names, or words of the answer). Unchanged control runs come first. If they do not give the recorded decision, nothing is blamed. If the endpoint does not serve the model, the result is an error.

## Alternatives
- **Repeat in the user's process (SDK)**: always has the right model and key, but works only while that process runs, and not from the UI or MCP.
- **A substitute model**: always gives an answer, often a wrong one.
- **Ask the model why**: cheap, but the reasons a model gives need not be what caused the decision.

## Trade-offs
Often 15 or more calls per explanation, and the server needs a key for the agent's model. Removing one part at a time misses causes that only work together; for retrieved documents, one extra test removes them all.
