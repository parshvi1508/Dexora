# ADR-078: Try and fix a prompt on the page

**Status**: Accepted (30 December 2026)

## Context
A new visitor could look at the demo, but using Dexora on their own agent took an account, an app key, a model key, an install and code. Most people leave before that. Why? also ended at the cause: trying a changed prompt was only possible over MCP or on the command line.

## Decision
- **Try a prompt** takes a system prompt, a request and tools, asks the model once, and records it as a run. No tool is called. From there everything works as for a recorded agent.
- **Fix it**, under the cause, repeats the step three times with a changed system prompt. What works can be saved as a test.
- Visitors of the demo can do all of this without an account. Without their own model key the demo budget pays, on models that the server chooses, with at most 3,000 characters and 1,000 answer tokens.
- Groq's free plan counts requests for each model. On Groq, a new run goes to the one of three models that has most calls left, and its explanation stays on that model while it answers. This gives visitors about three times as many calls a day.
- Groq also limits tokens, which Dexora does not count. When a model refuses in the middle of the work, the demo starts that work again on the next model, and the page names both. The unchanged runs then show whether the other model decides the same. This is only for the demo: with an own key, Dexora never changes the model.
- Visitors can store their own model key. It is encrypted, and deleted with their workspace after a day.
- A guide of five steps opens the first time somebody sees the demo, and again with **Guide**.

## Trade-offs
- A stranger's text now runs on the server's key. The limits on size, on each workspace and on each day keep the cost small, but the daily budget can be used up by a few people. Then the page asks for an own key. The recorded demo does not use the budget.
- One pasted request is not a whole agent. Mistakes that need several steps still need the SDK or an import.
- Parameters written as `refund(amount, reason)` are all text. Exact types need the JSON list.
