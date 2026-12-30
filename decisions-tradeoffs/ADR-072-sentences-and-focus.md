# ADR-072: Split at sentences, then narrow a cause down

**Status**: Accepted (30 December 2026)

## Context
Every part costs calls, so there are at most 12. Splitting at lines made one part of a prompt written as a paragraph, and blocks of lines in a long prompt. "Something in these 400 characters" does not tell anyone what to change.

## Decision
- With fewer than 12 parts, split the longest lines at a sentence until there are 12.
- When a cause has several sentences, search inside it by halving, with at most 12 single runs, and confirm with 3 more. The sentences found are stored next to the part as `focus`.
- Sentences are found with a small rule that knows common abbreviations. When in doubt it does not split.

## Alternatives
- **More than 12 parts**: precise, but the calls grow with the length of the prompt.
- **Replace the part by the sentence that was found**: shorter, but part numbers would then depend on the result, and "Try without it" and saved tests use those numbers.
- **A sentence library**: better for rare cases, but it is a large dependency with one model per language.

## Trade-offs
- Short prompts in long sentences now cost a few more calls than before.
- Halving finds one set of sentences that is enough, not every one.
- An unsteady model gets no focus, because single runs say little there.
- Numbers of older explanations no longer fit. They are refused with a request to run **Why?** again.
