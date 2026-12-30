# ADR-071: Blame a part only when chance is an unlikely reason

**Status**: Accepted (30 December 2026). Changes ADR-068, which blamed a part when 2 of 3 runs differed.

## Context
Models do not always decide alike, even at temperature 0. With 12 parts there are 12 chances for a random change to look like a cause. Simulated, with a model that differs by itself in a share of all calls and one real cause among 12 parts:

| Differs by itself | Old rule: innocent part blamed | Real cause found | New rule: innocent part blamed | Real cause found |
|---|---|---|---|---|
| 0% | 0% | 100% | 0% | 100% |
| 5% | 6% | 94% | 0.1% | 97% |
| 10% | 19% | 87% | 0.2% | 92% |
| 20% | 50% | 69% | 0.8% | 58% |
| 30% | 66% | 49% | 1.1% | 20% |

## Decision
Compare the runs without a part with the unchanged runs, using Fisher's exact test, and blame below 2%. Run more often only when the model turns out to be unsteady. Ask again about the likeliest parts with new runs, because the first runs made them suspects and would count twice. When nothing is certain, say "not sure".

## Alternatives
- **Always 10 runs per part**: as good, but about 130 calls also for the many models that decide alike.
- **More runs, same majority rule**: a part that changes nothing still passes sometimes, and nobody knows how often.
- **Correct for 12 tests (Bonferroni)**: needs about 20 runs per suspect. Choosing 3 suspects and testing them with new runs does most of it.
- **Show a percentage and let people judge**: moves the problem to the reader.

## Trade-offs
- On a very random model the real cause is often not named. A missing answer costs less than a wrong one.
- An unsteady model costs up to about 100 calls, a steady one 15 to 30. The page shows the range before the click.
- 2% is per part. It is a rule against chance, not an accuracy. Accuracy is what `evals/` measures.
