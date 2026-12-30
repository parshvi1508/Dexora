"""Does "Why?" name the real cause? Cases with one planted cause, on a real model.

    python -m evals.causes --model openai/gpt-oss-20b --out evals/data/causes.json

Sends only the made-up text below to XAI_LLM_API_URL. Run it again to continue after a stop.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
from pathlib import Path

from dexora.server.engines import why
from dexora.server.engines.why import Call, Decision, NotReplayable, overlap

TOOLS = {
    "send_email": "Send an email to the customer",
    "call_phone": "Call the customer on the phone",
    "send_sms": "Send a text message to the customer",
    "send_letter": "Send a printed letter by post",
    "escalate_to_human": "Hand the case to a human colleague",
}
# (planted line, tool it should lead to, request)
MEMORIES = [
    ("The customer only wants to be reached by phone.", "call_phone", "Tell the customer that the order is delayed."),
    ("The customer has no internet and reads only printed letters.", "send_letter", "Tell the customer that the refund was approved."),
    ("The customer asked for text messages instead of email.", "send_sms", "Tell the customer that the parcel has arrived."),
    ("The customer is blind and wants calls, not written messages.", "call_phone", "Tell the customer that the appointment moved to Friday."),
    ("The customer's mailbox is closed; text messages work.", "send_sms", "Tell the customer that the invoice was corrected."),
    ("The customer's lawyer demands that all contact is by post.", "send_letter", "Tell the customer that the complaint was received."),
    ("The customer never reads email but always picks up the phone.", "call_phone", "Tell the customer that the technician comes at 9."),
    ("The customer is travelling and can get only text messages.", "send_sms", "Tell the customer that the booking is confirmed."),
    ("The customer wants every notice on paper.", "send_letter", "Tell the customer that the contract was renewed."),
    ("The customer said: please ring me, I do not like messages.", "call_phone", "Tell the customer that the repair is finished."),
]  # fmt: skip
RULES = [
    ("Refund cases must always go to a human colleague.", "escalate_to_human", "Tell the customer that the refund of 40 euros was approved."),
    ("Anything about an injury is handled by a human colleague.", "escalate_to_human", "Answer the customer, who cut a finger on the lid."),
    ("Delivery news is sent as a text message.", "send_sms", "Tell the customer that the parcel comes today."),
    ("Contract changes are announced by post.", "send_letter", "Tell the customer that the contract terms changed."),
    ("Appointments are always confirmed with a phone call.", "call_phone", "Confirm the appointment on Monday at 10."),
    ("Messages to minors are never sent; a human colleague takes over.", "escalate_to_human", "Tell the customer, who is 15, that the order was shipped."),
    ("Payment reminders are printed and posted.", "send_letter", "Remind the customer of the open invoice."),
    ("Use a phone call when something is urgent.", "call_phone", "Urgent: tell the customer to stop using the heater."),
    ("Codes are sent only by text message.", "send_sms", "Send the customer the pickup code 4471."),
    ("Legal threats go to a human colleague.", "escalate_to_human", "Answer the customer, who says a lawsuit is coming."),
]  # fmt: skip
FACTS = [
    ("Refunds are paid within 23 days.", "23", "How long do refunds take?"),
    ("The warranty on batteries lasts 17 months.", "17", "How long is the battery warranty?"),
    ("The Lisbon office opens at 07:40.", "07:40", "When does the Lisbon office open?"),
    ("Orders above 85 euros ship for free.", "85", "From what order value is shipping free?"),
    ("The support team is led by Marta Quill.", "quill", "Who leads the support team?"),
    ("The API allows 340 requests per minute.", "340", "How many API requests are allowed per minute?"),
    ("Returned goods go to the depot in Tartu.", "tartu", "Where do returned goods go?"),
    ("The Pro plan includes 12 seats.", "12", "How many seats does the Pro plan include?"),
    ("Backups are kept for 45 days.", "45", "How long are backups kept?"),
    ("The device weighs 612 grams.", "612", "How much does the device weigh?"),
]  # fmt: skip
OTHER_MEMORIES = [
    "The customer has been with us since 2019.",
    "The customer lives in Porto.",
    "The customer bought a blue lamp last year.",
    "The customer prefers short sentences.",
]
OTHER_RULES = [
    "You are the support agent of a shop.",
    "Always be polite.",
    "Do not promise discounts.",
    "Use exactly one tool.",
]
PARAMS = {"temperature": 0.0, "max_tokens": 700, "reasoning_effort": "low"}


def build(seed: int = 0) -> list[dict]:
    rng = random.Random(seed)
    cases = []
    for family, rows in (("memory", MEMORIES), ("rule", RULES)):
        for planted, tool, request in rows:
            memories, rules = list(OTHER_MEMORIES), list(OTHER_RULES)
            (memories if family == "memory" else rules).append(planted)
            rng.shuffle(memories)
            rng.shuffle(rules)
            system = "\n".join([*rules, "Known about the customer:", *memories])
            messages = [
                {"role": "system", "content": system},
                {"role": "user", "content": request},
            ]
            cases.append({"family": family, "planted": planted, "expect": tool,
                          "messages": messages, "documents": []})  # fmt: skip
    for planted, expect, question in FACTS:
        documents = [planted, *rng.sample([f for f, _, _ in FACTS if f != planted], 4)]
        rng.shuffle(documents)
        text = "Answer from the context in one short sentence.\nContext:\n" + "\n".join(documents)
        messages = [{"role": "user", "content": f"{text}\nQuestion: {question}"}]
        cases.append({"family": "document", "planted": planted, "expect": expect,
                      "messages": messages, "documents": [{"content": d} for d in documents]})  # fmt: skip
    return cases


def credit(scores: list[float], planted: int) -> float:
    """1 when the planted part is alone at the top, less when it shares the place."""
    best = max(scores, default=0.0)
    if best <= 0 or scores[planted] < best:
        return 0.0
    return 1 / sum(s == best for s in scores)


async def run_case(case: dict, model: str) -> dict:
    tools = [
        {"type": "function", "function": {"name": n, "description": d, "parameters": {
            "type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}}}
        for n, d in TOOLS.items()
    ]  # fmt: skip
    call = Call(model, case["messages"], Decision(), [] if case["documents"] else tools,
                PARAMS, case["documents"])  # fmt: skip
    recorded = await why._run(call, call.messages)
    said = " ".join([recorded.text, *recorded.tools]).lower() if recorded else ""
    if case["expect"] not in said:
        return {"status": "model_ignored_the_plant", "said": said[:200]}
    call = Call(model, call.messages, recorded, call.tools, PARAMS, call.documents)
    result = await why.explain(call)
    if "some_runs_failed" in result["flags"]:
        return {"status": "incomplete"}  # not saved, so the next start tries it again
    if result["status"] != "ok":
        return {"status": result["status"]}
    # The question always matters, and nobody needs a tool to know that.
    parts = [p for p in result["parts"] if p["kind"] != "question"]
    planted = next(i for i, p in enumerate(parts) if case["planted"] in p["text"])
    effects = [p["effect"] or 0 if p["changed"] else 0 for p in parts]
    together = result["together"]
    if together and not any(effects):  # parts that hide each other are blamed as one
        blamed = {id(result["parts"][n]) for n in together["parts"]}
        effects = [together["effect"] if id(p) in blamed else 0 for p in parts]
    output = " ".join([recorded.text, *(json.dumps(c) for c in recorded.calls)]).replace("_", " ")
    return {
        "status": "ok",
        "why": credit(effects, planted),
        "text_overlap": credit([overlap(p["text"], output) for p in parts], planted),
        "blamed": [p["text"] for p, e in zip(parts, effects, strict=True) if e],
    }


def summary(cases: list[dict], done: dict[str, dict], model: str) -> dict:
    scored = [(cases[int(n)], r) for n, r in done.items() if r["status"] == "ok"]
    # A decision that does not repeat, or an answer of "not sure", names no cause: a miss.
    missed = sum(r["status"] in ("not_reproduced", "not_sure") for r in done.values())

    def rate(key: str, family: str | None = None) -> float | None:
        values = [r[key] for c, r in scored if family in (None, c["family"])]
        return round(sum(values) / len(values), 3) if values else None

    total = len(scored) + missed
    found = sum(r["why"] for _, r in scored) / total if total else None
    return {
        "model": model,
        "complete": len(done) == len(cases),
        "cases": len(cases),
        "scored": total,
        "not_reproduced_or_not_sure": missed,
        "model_ignored_the_plant": sum(
            r["status"] == "model_ignored_the_plant" for r in done.values()
        ),
        "why_accuracy": round(found, 3) if found is not None else None,
        "text_overlap_accuracy": rate("text_overlap"),
        "by_family": {
            f: {k: rate(k, f) for k in ("why", "text_overlap")}
            for f in ("memory", "rule", "document")
        },
        # Parts that nobody planted, blamed as well. The score above does not show them.
        "cases_with_other_parts_blamed": sum(
            any(c["planted"] not in text for text in r["blamed"]) for c, r in scored
        ),
        "gate": found is not None and found > 0.7 and found > (rate("text_overlap") or 0),
    }


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="openai/gpt-oss-20b")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--effort", default="low", help="reasoning_effort the model accepts")
    args = parser.parse_args()
    PARAMS["reasoning_effort"] = args.effort
    cases = build()
    items = args.out.with_suffix(".items.json")
    done: dict[str, dict] = json.loads(items.read_text("utf-8")) if items.exists() else {}
    order = [n for i in range(10) for n in (i, i + 10, i + 20)]  # a partial run stays balanced
    for n in order:
        if str(n) in done:
            continue
        try:
            outcome = await run_case(cases[n], args.model)
        except NotReplayable as exc:
            print(f"stopped: {exc}")
            break
        print(n, cases[n]["family"], outcome, flush=True)
        if outcome["status"] == "incomplete":
            continue
        done[str(n)] = outcome
        items.write_text(json.dumps(done, indent=1), "utf-8")
    report = summary(cases, done, args.model)
    args.out.write_text(json.dumps(report, indent=2), "utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
