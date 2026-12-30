"""Does "Why?" name the paragraph an answer came from? On HotpotQA, a public dataset (SPEC 26).

    python -m evals.hotpot --model openai/gpt-oss-20b --cases 50 --out hotpot.json

Each question comes with 10 Wikipedia paragraphs. Annotators marked the 2 that hold the answer.
The questions are read from huggingface.co and sent to XAI_LLM_API_URL, about 20 calls each.
Run it again to continue after a stop. The dataset is CC BY-SA 4.0 and is not stored here.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import re
from pathlib import Path

import httpx

from dexora.server.engines import why
from dexora.server.engines.why import Call, Decision, NotReplayable, overlap

ROWS = "https://datasets-server.huggingface.co/rows"
QUESTIONS = 7405  # validation split of the "distractor" setting
SEED = 0
PROMPT = (
    "Answer the question from the context in at most five words, without explanation.\nContext:"
)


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


async def run_case(row: dict, model: str, params: dict) -> dict:
    texts = paragraphs(row)
    prompt = "\n".join([PROMPT, *(t for t, _ in texts), f"Question: {row['question']}"])
    documents = [{"content": t} for t, _ in texts]
    call = Call(model, [{"role": "user", "content": prompt}], Decision(), [], params, documents)
    recorded = await why._run(call, call.messages)
    if recorded is None:
        return {"status": "incomplete"}
    if f" {words(row['answer'])} " not in f" {words(recorded.text)} ":
        return {"status": "wrong_answer"}
    result = await why.explain(Call(model, call.messages, recorded, [], params, documents))
    if "some_runs_failed" in result["flags"]:
        return {"status": "incomplete"}  # not saved, so the next start tries it again
    if result["status"] != "ok":
        return {"status": result["status"]}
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
    return {
        "status": "ok",
        "why": gold_share(effects, gold),
        "text_overlap": gold_share([overlap(p["text"], recorded.text) for p, _ in found], gold),
        "only_together": bool(together) and any(effects),
        "blamed": sum(e > 0 for e in effects),
        "blamed_and_marked": sum(e > 0 and g for e, g in zip(effects, gold, strict=True)),
    }


def summary(done: dict[str, dict], cases: int, model: str) -> dict:
    ok = [r for r in done.values() if r["status"] == "ok"]
    named = [r for r in ok if r["blamed"]]
    unstable = sum(r["status"] in ("not_reproduced", "not_sure") for r in done.values())
    scored = len(ok) + unstable

    def rate(total: float, count: int) -> float | None:
        return round(total / count, 3) if count else None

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
        "text_overlap_top_is_marked": rate(sum(r["text_overlap"] for r in ok), scored),
        "blamed_paragraphs_marked": rate(
            sum(r["blamed_and_marked"] for r in ok), sum(r["blamed"] for r in ok)
        ),
        "chance": 0.2,
    }


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="openai/gpt-oss-20b")
    parser.add_argument("--effort", default="low", help="reasoning_effort the model accepts")
    parser.add_argument("--cases", type=int, default=50)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    params = {"temperature": 0.0, "max_tokens": 700, "reasoning_effort": args.effort}
    order = random.Random(SEED).sample(range(QUESTIONS), args.cases)
    items = args.out.with_suffix(".items.json")
    done: dict[str, dict] = json.loads(items.read_text("utf-8")) if items.exists() else {}
    async with httpx.AsyncClient(timeout=30) as client:
        for index in order:
            if str(index) in done:
                continue
            try:
                outcome = await run_case(await fetch(client, index), args.model, params)
            except (NotReplayable, httpx.HTTPError) as exc:
                print(f"stopped: {exc or type(exc).__name__}")
                break
            print(index, outcome, flush=True)
            if outcome["status"] != "incomplete":
                done[str(index)] = outcome
                items.write_text(json.dumps(done, indent=1), "utf-8")
    report = summary(done, args.cases, args.model)
    args.out.write_text(json.dumps(report, indent=2), "utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
