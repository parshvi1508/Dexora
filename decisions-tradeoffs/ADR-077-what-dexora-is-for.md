# ADR-077: For agents that act, through the coding agent

**Status**: Accepted (30 December 2026)

## Context
Trace viewers already show what an agent did. Without a clear use, Dexora looks like one more of them. A benchmark of the previous engine showed where Why? helps: it found the planted rule, memory or document behind a decision in 95% of 30 cases, against 57% for matching words. For the paragraph that a short answer was copied from, matching words was better (81% against 70%).

## Decision
- Dexora is for agents that call tools, when a wrong call costs something. It is not sold as a tool for question answering over documents.
- The main path is one loop: a wrong call, its cause, a changed prompt, a test that keeps it right.
- A coding agent can walk that whole loop over MCP, because it also has the code to fix. `save_test` and `run_tests` complete it.
- Accuracy is measured on prompts that others wrote (`evals/agents.py`), by removing the blamed part in new runs. Other ways to pick a part, such as asking the model for its reason, get the same check.

## Trade-offs
- MCP is a way in, not the advantage. Anyone can wrap an API. The advantage has to be that the named cause is right, so the scores are published, also when they are bad.
- The web page stays, for people who do not use a coding agent and for reading an explanation.
- A coding agent can start explanations, which cost model calls. The limit for each workspace applies.
