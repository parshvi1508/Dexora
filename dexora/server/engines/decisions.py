"""What a model decided, and whether two decisions are the same.

Tools are compared by name and then by their arguments. An argument that already differs between
unchanged runs is not compared, or random wording would be blamed on a part of the prompt.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from itertools import combinations
from typing import Any

import orjson

from dexora.sdk.scrubber import DEFAULT_REPLACEMENT

SAME_ANSWER = 0.6  # word overlap, as a share of the overlap between unchanged runs
NOISE_MARGIN = 0.05
SHORT_WORDS = 3  # a longer argument is free text, such as the body of an email
SAME_FREE_TEXT = 0.4  # word overlap from which two free texts say the same
ARGUMENT_EFFECT = 0.5  # the same tool with another argument; another tool counts 1
SHORT_ANSWER = 12  # words that carry meaning, in an answer compared by what it names
FACT_WORDS = 40  # in longer texts, one number or "not" says little about the whole

WORDS = re.compile(r"\d+(?:[.,]\d+)*|\w+")
_NUMBER = re.compile(r"\d+(?:[.,:]\d+)*")
_NEGATION = re.compile(r"\b(?:not|no|never|cannot|without)\b|n['’]t\b", re.IGNORECASE)

# Words that a model adds or drops without saying something else. "not" and "no" are not here.
_FILLER = frozenset(
    "a an the of in on at to for from by with and is are was were be been it its this that these"
    " those he she they his her their as".split()
)

Key = tuple[str, int, str]  # tool, which of its calls, path of the argument


@dataclass(frozen=True, slots=True)
class Decision:
    text: str = ""
    tools: tuple[str, ...] = ()
    calls: list[dict] = field(default_factory=list)

    @classmethod
    def of(cls, text: str, calls: list[tuple[str, Any]]) -> Decision:
        """`calls` holds names and arguments, which may still be JSON text."""
        found = [{"name": name, "args": _parsed(args)} for name, args in calls]
        return cls(text, tuple(sorted(name for name, _ in calls)), found)

    def summary(self) -> dict[str, Any]:
        return {"text": self.text[:2000], "tools": list(self.tools), "calls": self.calls[:10]}


def _parsed(args: Any) -> Any:
    if isinstance(args, str):
        try:
            return orjson.loads(args)
        except orjson.JSONDecodeError:
            pass
    return args


# --- text ---------------------------------------------------------------------


def overlap(a: str, b: str) -> float:
    """Share of words two texts have in common, from 0 to 1."""
    wa, wb = Counter(WORDS.findall(a.lower())), Counter(WORDS.findall(b.lower()))
    total = sum(wa.values()) + sum(wb.values())
    return 2 * sum((wa & wb).values()) / total if total else 1.0


def _named(text: str) -> set[str]:
    """The words that carry the meaning of a short answer, singular and without accents."""
    plain = unicodedata.normalize("NFKD", text.casefold())
    words = WORDS.findall("".join(c for c in plain if not unicodedata.combining(c)))
    return {
        w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w
        for w in words
        if w not in _FILLER
    }


def same_answer(a: str, b: str) -> bool:
    """Whether two short answers name the same, one of them with more words.

    "Bowie" and "It was David Bowie" are one answer. "Kansas City Chiefs" and "Kansas City Royals"
    are two, although most words match. Longer texts are not decided here."""
    one, two = _named(a), _named(b)
    if not one or not two or max(len(one), len(two)) > SHORT_ANSWER:
        return False
    return (one <= two or two <= one) and not contradicts(a, [b])


def _numbers(text: str) -> set[str]:
    return {n.replace(",", "") for n in _NUMBER.findall(text)}


def _other_numbers(text: str, others: list[str]) -> bool:
    """Whether a short text has numbers, but not those that all the others share."""
    if any(len(WORDS.findall(t)) > FACT_WORDS for t in (text, *others)):
        return False
    given, shared = _numbers(text), set.intersection(*map(_numbers, others))
    return bool(given) and not shared <= given


def contradicts(text: str, others: list[str]) -> bool:
    """Whether a short text says "not", or a number, where the others agree on something else.

    Words alone miss this: "refundable" and "not refundable" are almost the same text."""
    if any(len(WORDS.findall(t)) > FACT_WORDS for t in (text, *others)):
        return False
    negated = {bool(_NEGATION.search(t)) for t in others}
    if len(negated) == 1 and bool(_NEGATION.search(text)) not in negated:
        return True
    return _other_numbers(text, others)


# --- arguments ----------------------------------------------------------------


def _leaves(value: Any, path: str = "") -> Iterator[tuple[str, Any]]:
    if isinstance(value, dict):
        for key, item in value.items():
            yield from _leaves(item, f"{path}.{key}" if path else str(key))
    elif isinstance(value, list):
        for n, item in enumerate(value):
            yield from _leaves(item, f"{path}[{n}]")
    elif value is not None:
        yield path, value


def arguments(decision: Decision) -> dict[Key, Any]:
    """Every single value given to a tool."""

    def order(call: dict) -> tuple[str, bytes]:
        return call["name"], orjson.dumps(call.get("args"), option=orjson.OPT_SORT_KEYS)

    found: dict[Key, Any] = {}
    seen: Counter[str] = Counter()
    for call in sorted(decision.calls, key=order):
        name = call["name"]
        for path, value in _leaves(call.get("args")):
            found[name, seen[name], path] = value
        seen[name] += 1
    return found


def same_value(a: Any, b: Any) -> bool:
    if isinstance(a, str) and isinstance(b, str):
        if max(len(WORDS.findall(a)), len(WORDS.findall(b))) > SHORT_WORDS:
            return overlap(a, b) >= SAME_FREE_TEXT and not _other_numbers(a, [b])
        return a.casefold().split() == b.casefold().split()
    return isinstance(a, bool) == isinstance(b, bool) and a == b


# --- comparing with the unchanged runs ----------------------------------------


@dataclass(frozen=True, slots=True)
class Reference:
    """The unchanged runs, and how far they differ among themselves."""

    runs: list[Decision]
    tools: tuple[str, ...]
    agreement: float
    lowest: float
    args: dict[Key, Any] = field(default_factory=dict)  # those that every run gives alike
    varying: bool = False  # some argument differs between the unchanged runs
    not_repeated: list[dict] = field(default_factory=list)  # recorded with another value
    changed: int = 0  # unchanged runs that decided differently from the others

    @classmethod
    def of(cls, runs: list[Decision], recorded: Decision | None = None) -> Reference:
        tools, _ = Counter(r.tools for r in runs).most_common(1)[0]
        if not tools:
            same = [r for r in runs if not r.tools]
            return replace(cls._of_texts(same), changed=len(runs) - len(same) + _outliers(same))

        same = [r for r in runs if r.tools == tools]
        first, *others = [arguments(r) for r in same]
        settled = {
            key: value
            for key, value in first.items()
            if all(key in o for o in others)
            and all(same_value(a[key], b[key]) for a, b in combinations([first, *others], 2))
        }
        varying = len(settled) < len({key for a in (first, *others) for key in a})
        not_repeated: list[dict] = []
        given = arguments(recorded) if recorded and recorded.tools == tools else {}
        for key, value in list(settled.items()):
            if key not in given or same_value(given[key], value):
                continue
            del settled[key]  # the repeats cannot explain a value that they do not give
            if DEFAULT_REPLACEMENT not in str(given[key]):
                not_repeated.append(_change(key, given[key], value))
        share = len(same) / len(runs)
        return cls(
            same, tools, share, share, settled, varying, not_repeated, len(runs) - len(same)
        )

    @classmethod
    def _of_texts(cls, runs: list[Decision]) -> Reference:
        sims = [overlap(a.text, b.text) for a, b in combinations(runs, 2)] or [1.0]
        return cls(runs, (), sum(sims) / len(sims), min(sims))

    def changes(self, run: Decision) -> list[dict]:
        """Arguments of the same tools that a run gives differently."""
        if run.tools != self.tools:
            return []
        given = arguments(run)
        return [
            _change(key, value, given.get(key))
            for key, value in self.args.items()
            if key not in given or not same_value(value, given[key])
        ]

    def effect(self, run: Decision) -> tuple[float, bool]:
        """How far a run is from the unchanged ones (0 to 1), and whether that is a change."""
        if self.tools or run.tools:
            if run.tools != self.tools:
                return 1.0, True
            return (ARGUMENT_EFFECT, True) if self.changes(run) else (0.0, False)
        if any(same_answer(run.text, r.text) for r in self.runs):
            return 0.0, False
        near = sum(overlap(run.text, r.text) for r in self.runs) / len(self.runs)
        loss = max(0.0, self.agreement - near) / (self.agreement or 1.0)
        if contradicts(run.text, [r.text for r in self.runs]):
            return max(loss, ARGUMENT_EFFECT), True
        return loss, near < self.lowest - NOISE_MARGIN

    def only_wording(self, run: Decision) -> bool:
        """Whether a changed run makes the same calls, with other words in a longer text."""
        changes = self.changes(run)
        return bool(changes) and all(_reworded(c["from"], c["to"]) for c in changes)

    def matches(self, recorded: Decision) -> bool:
        if self.tools or recorded.tools:
            return recorded.tools == self.tools
        if any(same_answer(recorded.text, r.text) for r in self.runs):
            return True
        if contradicts(recorded.text, [r.text for r in self.runs]):
            return False
        near = sum(overlap(recorded.text, r.text) for r in self.runs) / len(self.runs)
        return near >= SAME_ANSWER * self.agreement


def _reworded(before: Any, after: Any) -> bool:
    if not isinstance(before, str) or not isinstance(after, str):
        return False
    if min(len(WORDS.findall(before)), len(WORDS.findall(after))) <= SHORT_WORDS:
        return False
    return not contradicts(after, [before])


def _outliers(texts: list[Decision]) -> int:
    """How many answers would count as changed when compared with the other ones."""
    if len(texts) < 3:
        return 0
    return sum(
        Reference._of_texts(texts[:n] + texts[n + 1 :]).effect(text)[1]
        for n, text in enumerate(texts)
    )


def _change(key: Key, before: Any, after: Any) -> dict:
    tool, _, path = key
    return {"tool": tool, "argument": path, "from": before, "to": after}
