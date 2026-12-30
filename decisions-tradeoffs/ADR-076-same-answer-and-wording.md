# ADR-076: Other words are not another decision

**Status**: Accepted (30 December 2026). Updates ADR-071.

## Context
ADR-071 keeps chance from being blamed. Two kinds of real but useless changes were left:
- A short answer in other words, such as "Bowie" for "David Bowie", counted as a changed answer.
- Without "The customer prefers short sentences" the agent used the same tool with a longer message. That is a true effect, but no answer to "why did it call?". It appeared in 3 of the 7 planted cases that a cancelled run finished.

## Decision
- Two short answers are the same when one names everything the other names, and neither says "not" or another number.
- A part that changes only the words of a longer argument is listed apart, as "changed only the wording", when another part decided the tool or a short argument.
- When no other part decided anything, the wording stays a cause. In an agent that answers through a tool, the text is the decision.

## Alternatives
- **Ask a model whether two answers mean the same**: more calls for each explanation, and a second model that can be wrong.
- **Ignore longer arguments**: hides wrong facts in an email.

## Trade-offs
- "It was led by Bowie" and "David Bowie" still count as two answers, because neither contains the other.
- A document that changes what an email says is listed as wording when another part decided to send it. The reader has to open that list.
