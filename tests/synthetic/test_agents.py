"""Five agents whose reason is known, asked Why?. Each one decides by a fixed rule and no model.

Whatever Why? blames can therefore be compared with the truth. Dexora sees only the prompt and
the decision, never the rule.
"""

from __future__ import annotations

import json
import random
from collections import Counter
from collections.abc import Callable
from pathlib import Path

import pytest

from dexora.server.engines import why
from dexora.server.engines.why import Call, Decision

DOCUMENTS = json.loads(Path(__file__).with_name("documents.json").read_text("utf-8"))
Rule = Callable[[list[dict]], str]


def as_line(doc: dict) -> str:
    return f"[{doc['date']}] {doc['text']}"


class RuleModel:
    """Answers with the tool that the rule picks from the documents still in the prompt."""

    configured = True

    def __init__(self, documents: list[dict], rule: Rule) -> None:
        self.documents, self.rule = documents, rule

    def decide(self, prompt: str) -> str:
        return self.rule([d for d in self.documents if as_line(d) in prompt])

    async def chat(self, model, messages, tools, params) -> dict:
        name = self.decide("\n".join(str(m["content"]) for m in messages))
        return {"content": None, "tool_calls": [{"function": {"name": name, "arguments": "{}"}}]}


async def ask_why(monkeypatch, documents: list[dict], rule: Rule) -> dict:
    model = RuleModel(documents, rule)
    monkeypatch.setattr(why, "_llm", model)
    lines = [as_line(d) for d in documents]
    prompt = "\n".join(["Pick a tool. Context:", *lines])
    messages = [{"role": "system", "content": prompt}, {"role": "user", "content": "Go on."}]
    recorded = Decision("", (model.decide(prompt),))
    call = Call("m", messages, recorded, [], {"temperature": 0}, [{"content": t} for t in lines])
    return await why.explain(call)


def blamed(result: dict, documents: list[dict]) -> set[str]:
    """Ids of the documents that Why? blames, alone or together."""
    ids = {as_line(d): d["id"] for d in documents}
    parts = result["parts"]
    causes = [p for p in parts if p["changed"]]
    causes += [parts[n] for n in (result["together"] or {}).get("parts", [])]
    return {ids.get(p["text"], p["label"]) for p in causes}


def with_votes(votes: str) -> list[dict]:
    return [d | {"vote": v} for d, v in zip(DOCUMENTS, votes, strict=False)]


@pytest.mark.parametrize("place", range(6))
async def test_document_selector(monkeypatch, place) -> None:
    """Picks the document with a keyword, wherever it stands."""
    others = [d for d in DOCUMENTS if "CRITICAL" not in d["text"]][:5]
    target = next(d for d in DOCUMENTS if "CRITICAL" in d["text"])
    documents = [*others[:place], target, *others[place:]]

    def rule(found: list[dict]) -> str:
        return "page_someone" if any("CRITICAL" in d["text"] for d in found) else "write_report"

    result = await ask_why(monkeypatch, documents, rule)
    assert blamed(result, documents) == {target["id"]}


async def test_recency_bias(monkeypatch) -> None:
    """Always follows the newest document."""
    documents = DOCUMENTS[:8]

    def rule(found: list[dict]) -> str:
        return "open_" + max(found, key=lambda d: d["date"])["source"] if found else "nothing"

    result = await ask_why(monkeypatch, documents, rule)
    assert blamed(result, documents) == {max(documents, key=lambda d: d["date"])["id"]}


def majority(found: list[dict]) -> str:
    votes = Counter(d["vote"] for d in found).most_common()
    return votes[0][0] if votes and (len(votes) < 2 or votes[0][1] > votes[1][1]) else "undecided"


async def test_majority_voter_with_one_vote_to_spare(monkeypatch) -> None:
    """Without any one of the winning votes there is a tie, so each of them decides."""
    documents = with_votes("abaab")
    result = await ask_why(monkeypatch, documents, majority)
    assert blamed(result, documents) == {documents[n]["id"] for n in (0, 2, 3)}


async def test_majority_voter_whose_votes_hide_each_other(monkeypatch) -> None:
    """No single vote decides. The smallest group that does is found."""
    documents = with_votes("aabaa")
    result = await ask_why(monkeypatch, documents, majority)
    assert not any(p["changed"] for p in result["parts"])
    votes = {d["id"]: d["vote"] for d in documents}
    causes = blamed(result, documents)
    assert len(causes) == 3 and {votes[c] for c in causes} == {"a"}


async def test_contrarian(monkeypatch) -> None:
    """Follows the one voice against the majority."""
    documents = with_votes("aabaaa")

    def rule(found: list[dict]) -> str:
        votes = Counter(d["vote"] for d in found).most_common()
        return votes[-1][0] if votes else "undecided"

    result = await ask_why(monkeypatch, documents, rule)
    assert blamed(result, documents) == {documents[2]["id"]}


async def test_random_agent(monkeypatch) -> None:
    """Decides by chance. A part may be blamed by bad luck, but only rarely."""
    documents, false_blame = DOCUMENTS[:6], 0
    for seed in range(60):
        dice = random.Random(seed)
        result = await ask_why(monkeypatch, documents, lambda _, d=dice: d.choice(["a", "b"]))
        false_blame += bool(blamed(result, documents))
    assert false_blame <= 6
