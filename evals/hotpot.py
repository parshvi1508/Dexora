"""Does "Why?" name the paragraph an answer came from? On HotpotQA, a public dataset.

    python -m evals.hotpot --model openai/gpt-oss-20b --cases 50 --out hotpot.json

Each question comes with 10 Wikipedia paragraphs. Annotators marked the 2 that hold the answer.
The questions are read from huggingface.co and sent to XAI_LLM_API_URL, about 30 calls each.
Run it again to continue after a stop. The dataset is CC BY-SA 4.0 and is not stored here.
"""

from __future__ import annotations

import asyncio
import random
import re
from dataclasses import replace

import httpx

from dexora.server.engines import why
from dexora.server.engines.decisions import Reference
from dexora.server.engines.why import Call, Decision, NotReplayable, overlap
from evals.runner import Server, arguments, run

ROWS = "https://datasets-server.huggingface.co/rows"
QUESTIONS = 7405  # validation split of the "distractor" setting
SEED = 1
CHECKS = 3
PROMPT = (
    "Answer the question from the context in at most five words, without explanation.\nContext:"
)


# Questions that were looked at while the engine was built. They never count as a result.
DEVELOPMENT = {
    index
    for seed, count in ((0, 200), (101, 400))
    for index in random.Random(seed).sample(range(QUESTIONS), count)
}


def questions(seed: int, count: int) -> list[int]:
    """A fixed random sample, so nobody can pick the good ones."""
    order = random.Random(seed).sample(range(QUESTIONS), count + len(DEVELOPMENT))
    return [index for index in order if index not in DEVELOPMENT][:count]


async def fetch(client: httpx.AsyncClient, index: int) -> dict:
    params: dict[str, str | int] = {
        "dataset": "hotpotqa/hotpot_qa",
        "config": "distractor",
        "split": "validation",
        "offset": index,
        "length": 1,
    }
    for attempt in range(4):
        resp = await client.get(ROWS, params=params)
        if resp.status_code == 200:
            return resp.json()["rows"][0]["row"]
        await asyncio.sleep(5 * (attempt + 1))
    raise NotReplayable(f"huggingface.co answered with HTTP {resp.status_code}")


def words(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.lower()))


def paragraphs(row: dict) -> list[tuple[str, bool]]:
    """Text of each paragraph, and whether annotators marked it."""
    gold = set(row["supporting_facts"]["title"])
    context = row["context"]
    return [
        (" ".join(f"{title}: {''.join(sentences)}".split()), title in gold)
        for title, sentences in zip(context["title"], context["sentences"], strict=True)
    ]


def gold_share(scores: list[float], gold: list[bool]) -> float:
    """Share of marked paragraphs among those with the highest score. 0 when none has one."""
    best = max(scores, default=0.0)
    if best <= 0:
        return 0.0
    top = [g for s, g in zip(scores, gold, strict=True) if s == best]
    return sum(top) / len(top)


def is_right(row: dict, text: str) -> bool:
    return f" {words(row['answer'])} " in f" {words(text)} "


async def changes_without(call: Call, prompt: str, texts: list[str]) -> float | None:
    """How often the answer changes in new runs without these paragraphs. None without answers."""
    for text in texts:
        prompt = prompt.replace(text + "\n", "", 1)
    before = await why._repeat(call, call.messages, CHECKS)
    after = await why._repeat(call, [{"role": "user", "content": prompt}], CHECKS)
    if len(before) < CHECKS or len(after) < CHECKS:
        return None
    reference = Reference.of(before)
    return sum(reference.effect(run)[1] for run in after) / CHECKS


async def run_case(row: dict, model: str, params: dict, server: Server) -> dict:
    texts = paragraphs(row)
    prompt = "\n".join([PROMPT, *(t for t, _ in texts), f"Question: {row['question']}"])
    documents = [{"content": t} for t, _ in texts]
    call = server.at(
        Call(model, [{"role": "user", "content": prompt}], Decision(), [], params, documents)
    )
    recorded = await why._run(call, call.messages)
    if recorded is None:
        return {"status": "incomplete"}
    if not is_right(row, recorded.text):
        return {"status": "wrong_answer"}
    # Without any paragraph: an answer the model knows by heart was not caused by one.
    bare = "\n".join([PROMPT, f"Question: {row['question']}"])
    alone = await why._repeat(call, [{"role": "user", "content": bare}], CHECKS)
    if len(alone) < CHECKS:
        return {"status": "incomplete"}
    known = sum(is_right(row, run.text) for run in alone) * 2 > CHECKS
    result = await why.explain(replace(call, recorded=recorded))
    if "some_runs_failed" in result["flags"]:
        return {"status": "incomplete"}  # not saved, so the next start tries it again
    if result["status"] != "ok":
        return {"status": result["status"], "known": known}
    marks = {t: g for t, g in texts}
    found = [(p, marks[p["text"]]) for p in result["parts"] if p["text"] in marks]
    if len(found) != len(texts):
        return {"status": "parts_do_not_match", "parts": len(found)}
    gold = [g for _, g in found]
    effects = [(p["effect"] or 0.0) if p["changed"] else 0.0 for p, _ in found]
    together = result["together"]
    if together and not any(effects):  # paragraphs that hide each other are blamed as one
        blamed = {id(result["parts"][n]) for n in together["parts"]}
        effects = [together["effect"] if id(p) in blamed else 0.0 for p, _ in found]
    shared = [overlap(p["text"], recorded.text) for p, _ in found]
    named = [p["text"] for (p, _), e in zip(found, effects, strict=True) if e]
    likeliest = found[shared.index(max(shared))][0]["text"]
    return {
        "status": "ok",
        "known": known,
        "without_blamed": await changes_without(call, prompt, named) if named else None,
        "without_overlap_pick": await changes_without(call, prompt, [likeliest]),
        "why": gold_share(effects, gold),
        "text_overlap": gold_share(shared, gold),
        "only_together": bool(together) and any(effects),
        "blamed": sum(e > 0 for e in effects),
        "blamed_and_marked": sum(e > 0 and g for e, g in zip(effects, gold, strict=True)),
    }


def summary(done: dict[str, dict], cases: int, model: str) -> dict:
    ok = [r for r in done.values() if r["status"] == "ok"]
    named = [r for r in ok if r["blamed"]]
    missed = [r for r in done.values() if r["status"] in ("not_reproduced", "not_sure")]
    unstable = len(missed)
    scored = len(ok) + unstable
    needed = [r for r in ok if not r["known"]]
    needed_scored = len(needed) + sum(not r["known"] for r in missed)

    def rate(total: float, count: int) -> float | None:
        return round(total / count, 3) if count else None

    def mean(rows: list[dict], key: str) -> float | None:
        values = [r[key] for r in rows if r[key] is not None]
        return rate(sum(values), len(values))

    return {
        "dataset": "HotpotQA distractor, validation",
        "model": model,
        "complete": len(done) == cases,
        "cases_run": len(done),
        "wrong_answer": sum(r["status"] == "wrong_answer" for r in done.values()),
        "other": len(done) - scored - sum(r["status"] == "wrong_answer" for r in done.values()),
        "scored": scored,
        "not_reproduced_or_not_sure": unstable,
        # The model can know an answer without the context. Then no paragraph is the cause.
        "no_paragraph_blamed": len(ok) - len(named),
        "only_together": sum(r["only_together"] for r in ok),
        "why_top_is_marked": rate(sum(r["why"] for r in ok), scored),
        "why_top_is_marked_when_it_blames": rate(sum(r["why"] for r in named), len(named)),
        # Only where the model needed the paragraphs, so that one of them is the cause.
        "needs_paragraphs": {
            "scored": needed_scored,
            "no_paragraph_blamed": sum(not r["blamed"] for r in needed),
            "why_top_is_marked": rate(sum(r["why"] for r in needed), needed_scored),
            "text_overlap_top_is_marked": rate(
                sum(r["text_overlap"] for r in needed), needed_scored
            ),
        },
        # New runs, not those that Why? saw.
        "answer_changes_without_blamed": mean(ok, "without_blamed"),
        "answer_changes_without_overlap_pick": mean(ok, "without_overlap_pick"),
        "text_overlap_top_is_marked": rate(sum(r["text_overlap"] for r in ok), scored),
        "blamed_paragraphs_marked": rate(
            sum(r["blamed_and_marked"] for r in ok), sum(r["blamed"] for r in ok)
        ),
        "chance": 0.2,
    }


async def main() -> None:
    parser = arguments("Why? on HotpotQA")
    parser.add_argument("--cases", type=int, default=50)
    parser.add_argument("--seed", type=int, default=SEED)
    args = parser.parse_args()
    params = {"temperature": 0.0, "max_tokens": 700, "reasoning_effort": args.effort}
    async with httpx.AsyncClient(timeout=30) as client:

        async def case(key: str, server: Server) -> dict:
            return await run_case(await fetch(client, int(key)), args.model, params, server)

        order = [str(n) for n in questions(args.seed, args.cases)]
        await run(order, case, args, lambda done: summary(done, args.cases, args.model))


if __name__ == "__main__":
    asyncio.run(main())
