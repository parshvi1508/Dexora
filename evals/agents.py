"""Does "Why?" find what really decides, on prompts that nobody at Dexora wrote?

    python -m evals.agents --model openai/gpt-oss-20b --cases 60 --out agents.json

Takes random moments from recorded conversations of tau-bench (Sierra, MIT licence): support agents
of a shop and an airline, with their real policies, tools, customers and tool results. Nobody
marked the causes, so this asks for them directly: the part that is blamed is removed in NEW runs,
and the decision either changes or it does not. The same is done with the parts that other methods
pick: the model that decided is asked for its reason, words are matched, and one part is drawn.

The prompts are read from github.com and sent to XAI_LLM_API_URL, about 40 calls per case.
"""

from __future__ import annotations

import ast
import asyncio
import io
import json
import random
import re
import tarfile
from collections import Counter
from dataclasses import replace

import httpx

from dexora.server.engines import why
from dexora.server.engines.decisions import Reference
from dexora.server.engines.why import Call, Decision, overlap
from evals.runner import Server, arguments, run

COMMIT = "59a200c6d575d595120f1cb70fea53cef0632f6b"
SOURCE = f"https://codeload.github.com/sierra-research/tau-bench/tar.gz/{COMMIT}"
DOMAINS = ("retail", "airline")
MAX_CHARS = 14_000  # policy and conversation, so that they fit the context of a small GPU
CHECKS = 3
SEED = 1
METHODS = ("why", "asked_the_model", "text_overlap", "random_part")


def read_tool(code: str) -> dict | None:
    """The description of a tool, read from its file without running it."""
    for node in ast.walk(ast.parse(code)):
        if isinstance(node, ast.FunctionDef) and node.name == "get_info":
            for step in node.body:
                if isinstance(step, ast.Return) and step.value:
                    return ast.literal_eval(step.value)
    return None


async def download() -> tuple[dict[str, list[dict]], dict[str, list[dict]]]:
    """Tools and recorded conversations of each domain."""
    async with httpx.AsyncClient(timeout=300, follow_redirects=True) as client:
        packed = (await client.get(SOURCE)).raise_for_status().content
    tools: dict[str, list[dict]] = {d: [] for d in DOMAINS}
    talks: dict[str, list[dict]] = {}
    with tarfile.open(fileobj=io.BytesIO(packed), mode="r:gz") as archive:
        for member in sorted(archive.getmembers(), key=lambda m: m.name):
            found = archive.extractfile(member) if member.isfile() else None
            if found is None:
                continue
            for domain in DOMAINS:
                if f"/envs/{domain}/tools/" in member.name and member.name.endswith(".py"):
                    if info := read_tool(found.read().decode()):
                        tools[domain].append(info)
                elif member.name.endswith(f"historical_trajectories/gpt-4o-{domain}.json"):
                    talks[domain] = json.loads(found.read())
    return tools, talks


def choose(talks: dict[str, list[dict]], count: int, seed: int = SEED) -> dict[str, dict]:
    """Random moments before the agent acted, at most one for each task of the benchmark."""
    rng, found = random.Random(seed), {}
    for domain in DOMAINS:
        by_task: dict[int, list[dict]] = {}
        for talk in talks[domain]:
            by_task.setdefault(talk["task_id"], []).append(talk)
        for task, runs in sorted(by_task.items()):
            messages = rng.choice(runs)["traj"]
            turns = [
                n
                for n, m in enumerate(messages)
                if m["role"] == "assistant"
                and messages[n - 1]["role"] in ("user", "tool")
                and sum(len(str(x.get("content") or "")) for x in messages[:n]) <= MAX_CHARS
            ]
            if turns:
                n = rng.choice(turns)
                found[f"{domain}-{task}-{n}"] = {"domain": domain, "messages": messages[:n]}
    keys = rng.sample(sorted(found), min(count, len(found)))
    return {key: found[key] for key in keys}


async def reason_given(call: Call, decision: Decision, texts: list[str]) -> int | None:
    """What people do without Dexora: ask the model why. The number of the part it names."""
    numbered = "\n\n".join(f"[{n}] {text}" for n, text in enumerate(texts))
    question = (
        "An AI agent got a prompt with these numbered parts:\n\n"
        f"{numbered}\n\nThe agent then decided:\n{json.dumps(decision.summary())}\n\n"
        "Which single part was the main reason for this decision? Answer with its number only."
    )
    asked = replace(call, tools=[])
    answer = await why._run(asked, [{"role": "user", "content": question}])
    given = re.findall(r"\d+", answer.text) if answer else []
    return int(given[-1]) if given and int(given[-1]) < len(texts) else None


async def run_case(case: dict, tools: list[dict], key: str, model: str, params: dict,
                   server: Server) -> dict:  # fmt: skip
    messages = why.read_messages({"messages": case["messages"]})
    call = server.at(Call(model, messages, Decision(), tools, params))
    recorded = await why._run(call, messages)
    if recorded is None:
        return {"status": "incomplete"}
    call = replace(call, recorded=recorded)
    result = await why.explain(call)
    about = {"domain": case["domain"], "decision": "tool" if recorded.tools else "reply"}
    if "some_runs_failed" in result["flags"]:
        return {"status": "incomplete"}
    if result["status"] != "ok":
        return {"status": result["status"], **about}

    parts = why.split_parts(call)
    tested = [n for n in why.tested_parts(parts) if parts[n].kind != "question"]
    shown = result["parts"]
    named = [n for n in tested if shown[n]["changed"]]
    together = (result["together"] or {}).get("parts", [])
    innocent = [n for n in tested if n not in named and n not in together
                and not shown[n]["unsure"] and not shown[n]["wording"]]  # fmt: skip
    texts = [parts[n].text for n in tested]
    said = " ".join([recorded.text, *(json.dumps(c) for c in recorded.calls)]).replace("_", " ")
    shares = [overlap(text, said) for text in texts]
    reason = await reason_given(call, recorded, texts)
    rng = random.Random(key)
    strongest = max(named, key=lambda n: shown[n]["effect"], default=None)
    picks: dict[str, list[int] | None] = {
        "why": [strongest] if strongest is not None else together or None,
        "asked_the_model": [tested[reason]] if reason is not None else None,
        "text_overlap": [tested[shares.index(max(shares))]] if tested else None,
        "random_part": [rng.choice(tested)] if tested else None,
        "innocent_part": [rng.choice(innocent)] if innocent else None,
    }

    async def changes(removed: list[int] | None) -> float | None:
        if not removed:
            return None
        runs = await why._repeat(call, why.without(messages, [parts[n] for n in removed]), CHECKS)
        if len(runs) < CHECKS:
            raise RuntimeError("a check got no answer")
        return sum(reference.effect(r)[1] for r in runs) / CHECKS

    unchanged = await why._repeat(call, messages, CHECKS)
    if len(unchanged) < CHECKS:
        return {"status": "incomplete"}
    reference = Reference.of(unchanged)
    return {
        "status": "ok",
        **about,
        "parts": len(tested),
        "named": len(named),
        "together": len(together),
        "focus": [shown[n].get("focus") for n in named if shown[n].get("focus")],
        "kinds": [parts[n].kind for n in picks["why"] or []],
        "repeats_alike": reference.changed == 0,
        "changes": {name: await changes(pick) for name, pick in picks.items()},
    }


def summary(done: dict[str, dict], cases: int) -> dict:
    ok = [r for r in done.values() if r["status"] == "ok"]
    status = Counter(r["status"] for r in done.values())

    def mean(values: list[float]) -> float | None:
        return round(sum(values) / len(values), 3) if values else None

    def table(rows: list[dict]) -> dict:
        """How often the decision changes in new runs without the picked part. No pick counts 0."""
        return {
            name: {
                "changes": mean([r["changes"][name] or 0.0 for r in rows]),
                "changes_when_it_picks": mean(
                    [r["changes"][name] for r in rows if r["changes"][name] is not None]
                ),
                "picks": sum(r["changes"][name] is not None for r in rows),
            }
            for name in METHODS
        }

    return {
        "dataset": f"tau-bench {COMMIT[:7]}, gpt-4o conversations",
        "complete": len(done) == cases,
        "cases_run": len(done),
        "explained": len(ok),
        "not_reproduced": status["not_reproduced"],
        "not_sure": status["not_sure"],
        "kinds_of_cause": dict(Counter(k for r in ok for k in set(r["kinds"]))),
        "all": table(ok),
        "tool_decisions": {"cases": sum(r["decision"] == "tool" for r in ok)}
        | table([r for r in ok if r["decision"] == "tool"]),
        # A part that Why? calls harmless should not change anything.
        "changes_without_an_innocent_part": mean(
            [
                r["changes"]["innocent_part"]
                for r in ok
                if r["changes"]["innocent_part"] is not None
            ]
        ),
    }


async def main() -> None:
    parser = arguments("Why? on real agent conversations")
    parser.add_argument("--cases", type=int, default=60)
    parser.add_argument("--seed", type=int, default=SEED)
    args = parser.parse_args()
    params = {"temperature": 0.0, "max_tokens": 1000, "reasoning_effort": args.effort}
    tools, talks = await download()
    cases = choose(talks, args.cases, args.seed)

    async def case(key: str, server: Server) -> dict:
        found = cases[key]
        return await run_case(found, tools[found["domain"]], key, args.model, params, server)

    await run(list(cases), case, args, lambda done: summary(done, len(cases)))


if __name__ == "__main__":
    asyncio.run(main())
