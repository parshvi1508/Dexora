# 27: A "Why?" you can trust, a clean start, a clean repository

SPEC 25 is the product and SPEC 26 the way in. This file fixes what an audit found on 30 December 2026.
Where it disagrees with an older file, this one wins.

## What was wrong
1. **False blame.** A part was blamed when 2 of 3 runs without it differed. A model that differs by itself
   in 20% of calls then blamed an innocent part in half of all explanations.
2. **Coarse blame.** Parts were whole lines. A prompt written as one paragraph was one part, and in a long
   prompt a block of lines was blamed.
3. **A confusing demo.** Every step showed the same 126,881 ms (waiting for a rate limit) and 0 tokens, and
   an obvious instruction was blamed next to the stale memory.
4. **Two engines.** The first attribution engine was still there, used only by its own tests.

## 1. When a part is blamed (ADR-071)
- 3 unchanged runs, and one run without each part. Where the decision changes, two more.
- When anything changed: 6 unchanged runs. When the runs of one call disagree with each other, the model is
  **unsteady**: 10 unchanged runs, 3 runs for every part, and 10 new ones for the 3 likeliest parts.
- A part is a cause only when chance alone would give its result in at most 2% of cases (Fisher's exact test
  against the unchanged runs). Up to 20% it is shown as **may matter, not proven**.
- `status` is `not_sure` when the model is unsteady and nothing can be blamed, and `not_reproduced` when the
  unchanged call mostly decides something else.
- A combination of parts is narrowed down only for a steady model.

## 2. What a part is (ADR-072)
- A line, or a sentence of a line while there are fewer than 12 parts. The longest lines are split first.
- The question is a part of its own, also in the middle of a paragraph.
- A cause that has several sentences is narrowed down with at most 12 single runs, then confirmed with 3.
  The part keeps its text and number, and `focus` holds the sentences that matter.
- "Try without it" and saved tests use part numbers. For an explanation of an older version they ask for a
  new one, because its numbers mean other parts.

## 3. The first five minutes
- The demo agent must call a tool (`tool_choice`), so that no instruction competes with the stale memory.
- Its time is the time of the answer, without waiting for a rate limit. Tokens are those the provider counted.
- A recording made with the older rules is not shown.
- Times are shown as ms, seconds or minutes. Unknown tokens are shown as a dash.
- PyPI gets a release that has everything the README names, such as `dexora test`.

## 4. Clean repository (ADR-073)
The first engine, its tests, unused settings, unused hosting files and unused artwork leave the repository.

## Gate
- With a simulated model that differs by itself in 5, 10 or 20% of calls, an innocent part is blamed in at
  most 3% of explanations (`tests/unit/test_why.py`, 200 explanations each).
- No explanation makes more calls than the page announced.
- The demo shows a real time, real tokens, and the stale memory as the only cause besides the question.

## Not in this version
Shared teams, causes across steps, tool descriptions as a cause. The benchmarks in `evals/README.md` have to be
run again on this engine before any accuracy is quoted.
