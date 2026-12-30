# ADR-075: One queue for explanations, and Redis Streams in front of it

**Status**: Accepted (30 December 2026). Updates ADR-063.

## Context
There were two ways to an explanation. A click made a job in Postgres, which survives a restart and counts against the limits. The Redis stream, for runs explained without a click, called the engine directly: a restart in the middle lost the paid calls, and a second server could repeat them. It was off by default and only the operator could turn it on, so nobody used it.

## Decision
- The stream only hands over new runs. Its worker picks the step and asks for a job in Postgres, like a click does. Limits, retries and restarts work the same way for both.
- The owner of a workspace can turn on **Explain failed runs without a click**. It is off by default, because one explanation is 15 model calls or more and the owner pays for them.
- One step per run is explained: the last model call, where the run ended.
- Runs that cannot be handed over wait in the dead letter list. The operator sees them on the Health page and can try them again.
- Without Redis the same work happens in the server that received the run.

## Alternatives
- **Remove the stream**: with one server, Postgres alone is enough. With several, the stream keeps the choice of a step out of the request that records a run, and it is tested.
- **Move the jobs into Redis too**: Redis is optional here, and a job that costs money should be where the result is.

## Trade-offs
- A failed run is explained by its last model call, although the cause can be an earlier step. The result says so when a cause came from an earlier step.
- Without Redis, a run recorded in the second before a crash is not explained by itself. A click still works.
