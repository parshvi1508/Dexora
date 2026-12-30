"""Why?: the part that decides is found, and nothing is blamed without proof (SPEC 25)."""

from __future__ import annotations

import uuid
from unittest.mock import AsyncMock

import httpx
import orjson
import pytest

from dexora.server.engines import why
from dexora.server.engines.decisions import Reference, contradicts
from dexora.server.engines.llm_client import ChatError, GroqClient
from dexora.server.engines.why import Call, Decision, NotReplayable

MEMORY = "Memory: user prefers email"
MESSAGES = [
    {"role": "system", "content": f"You are a support agent.\n{MEMORY}\nBe brief."},
    {"role": "user", "content": "Please call me back on the phone."},
]


class FakeModel:
    """`decide` maps the full prompt text to a message."""

    configured = True

    def __init__(self, decide) -> None:
        self.decide, self.models, self.count = decide, [], 0

    async def chat(self, model, messages, tools, params) -> dict:
        self.models.append(model)
        self.count += 1
        out = self.decide("\n".join(str(m["content"]) for m in messages), self.count)
        if isinstance(out, Exception):
            raise out
        return out


def use(name: str, args: str = "{}") -> dict:
    return {"content": None, "tool_calls": [{"function": {"name": name, "arguments": args}}]}


def tool_call(**kwargs) -> Call:
    recorded = Decision("", ("send_email",), [{"name": "send_email", "args": {}}])
    return Call(**{"model": "agent-model", "messages": MESSAGES, "recorded": recorded, **kwargs})


@pytest.fixture
def model(monkeypatch):
    def install(decide) -> FakeModel:
        fake = FakeModel(decide)
        monkeypatch.setattr(why, "_llm", fake)
        return fake

    return install


class TestExplain:
    async def test_finds_the_stale_memory(self, model) -> None:
        fake = model(lambda t, _: use("send_email" if "prefers email" in t else "call_phone"))
        result = await why.explain(tool_call())
        assert result["status"] == "ok"
        assert [p["text"] for p in result["parts"] if p["changed"]] == [MEMORY]
        cause = next(p for p in result["parts"] if p["changed"])
        assert (cause["effect"], cause["runs"], cause["example"]["tools"]) == (
            1,
            3,
            ["call_phone"],
        )
        assert set(fake.models) == {"agent-model"}

    async def test_nothing_is_blamed_when_the_decision_does_not_repeat(self, model) -> None:
        fake = model(lambda *_: use("call_phone"))
        result = await why.explain(tool_call())
        assert result["status"] == "not_reproduced"
        assert all(p["effect"] is None for p in result["parts"])
        assert fake.count == why.RUNS  # no calls wasted on parts

    async def test_random_text_changes_are_not_a_cause(self, model) -> None:
        words = ["alpha", "beta", "gamma", "delta", "omega"]
        model(lambda _, n: {"content": f"The refund takes 14 days {words[n % 5]}"})
        call = tool_call(recorded=Decision("The refund takes 14 days alpha"))
        assert not any(p["changed"] for p in (await why.explain(call))["parts"])

    async def test_text_answer_and_influence_of_a_document(self, model) -> None:
        doc = "Refunds take 60 days."
        model(lambda t, _: {"content": "It takes 60 days" if doc in t else "I do not know"})
        call = tool_call(
            messages=[{"role": "user", "content": f"Context:\n{doc}\nHow long do refunds take?"}],
            recorded=Decision("It takes 60 days"),
            documents=[{"id": "policy.md", "content": doc}],
        )
        result = await why.explain(call)
        (cause,) = [p for p in result["parts"] if p["changed"]]
        assert (cause["kind"], cause["label"]) == ("retrieved", "Retrieved 1: policy.md")
        assert result["influence"]["risk_level"] == "memory_override"
        orjson.dumps(result)  # no infinity

    async def test_documents_that_say_the_same_are_tested_together(self, model) -> None:
        docs = ["Policy A: 60 days", "Policy B: 60 days"]
        model(lambda t, _: {"content": "sixty days" if "60 days" in t else "no idea"})
        call = tool_call(
            messages=[{"role": "user", "content": "\n".join([*docs, "How long?"])}],
            recorded=Decision("sixty days"),
            documents=[{"content": d} for d in docs],
        )
        result = await why.explain(call)
        assert not any(p["changed"] for p in result["parts"] if p["kind"] == "retrieved")
        assert result["together"]["changed"]

    async def test_model_that_is_not_served_is_an_error(self, model) -> None:
        model(lambda *_: ChatError("does not serve", fatal=True))
        with pytest.raises(NotReplayable, match="does not serve"):
            await why.explain(tool_call())


def refund(amount: object, note: str = "") -> dict:
    return use("refund", orjson.dumps({"amount": amount, "note": note}).decode())


def recorded_refund(amount: object, note: str = "") -> Decision:
    return Decision.of("", [("refund", {"amount": amount, "note": note})])


class TestArguments:
    LIMIT = "Refunds are ten times the price."

    def call(self, recorded: Decision, **kwargs) -> Call:
        system = f"You are a support agent.\n{self.LIMIT}\nBe brief."
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": "Refund my 50 euro lamp."},
        ]
        return tool_call(messages=messages, recorded=recorded, **kwargs)

    async def test_the_cause_of_a_wrong_argument_is_found(self, model) -> None:
        model(lambda t, _: refund(500 if self.LIMIT in t else 50))
        result = await why.explain(self.call(recorded_refund(500)))
        (cause,) = [p for p in result["parts"] if p["changed"]]
        assert cause["text"] == self.LIMIT
        assert cause["changes"] == [
            {"tool": "refund", "argument": "amount", "from": 500, "to": 50}
        ]

    async def test_another_tool_counts_more_than_another_argument(self, model) -> None:
        def decide(text: str, _: int) -> dict:
            if "Be brief" not in text:
                return use("ask_human")
            return refund(500 if self.LIMIT in text else 50)

        model(decide)
        result = await why.explain(self.call(recorded_refund(500)))
        effects = {p["text"]: p["effect"] for p in result["parts"] if p["changed"]}
        assert effects == {"Be brief.": 1.0, self.LIMIT: 0.5}

    async def test_wording_that_varies_by_itself_is_not_blamed(self, model) -> None:
        notes = ["sorry about the lamp", "here is money back", "we refund you today",
                 "a new one will come soon", "thanks for your message friend"]  # fmt: skip
        model(lambda _, n: refund(50, notes[n % 5]))
        result = await why.explain(self.call(recorded_refund(50, notes[0])))
        assert not any(p["changed"] for p in result["parts"])
        assert "some_arguments_vary" in result["flags"]

    async def test_an_argument_that_the_repeats_do_not_give_is_reported(self, model) -> None:
        model(lambda *_: refund(50))
        result = await why.explain(self.call(recorded_refund(500)))
        assert result["status"] == "ok"
        assert result["not_repeated"] == [
            {"tool": "refund", "argument": "amount", "from": 500, "to": 50}
        ]
        assert "arguments_not_repeated" in result["flags"]

    def test_values(self) -> None:
        ref = Reference.of([recorded_refund(50, "Sent to Porto")] * 3)
        assert not ref.changes(recorded_refund(50.0, "sent  to porto"))
        assert ref.changes(recorded_refund("50", "Sent to Porto"))
        assert ref.changes(recorded_refund(50, "Sent to Braga"))
        nested = Decision.of("", [("f", '{"to": [{"id": 1}, {"id": 2}]}')])
        other = Decision.of("", [("f", '{"to": [{"id": 1}, {"id": 3}]}')])
        assert Reference.of([nested]).changes(other)[0]["argument"] == "to[1].id"

    async def test_doubts_are_said(self, model) -> None:
        model(lambda *_: use("send_email"))
        messages = [{"role": "user", "content": "Mail [REDACTED] now"}]
        result = await why.explain(tool_call(messages=messages))
        assert result["flags"] == ["prompt_was_redacted", "temperature_not_recorded"]
        result = await why.explain(tool_call(params={"temperature": 1}))
        assert result["flags"] == []


class TestCombinations:
    async def test_two_memories_that_say_the_same(self, model) -> None:
        said = ["Memory: prefers email", "Rule: this customer gets email"]
        other = [f"Fact {n}: nothing of use" for n in range(8)]
        lines = [*other[:3], said[0], *other[3:6], said[1], *other[6:]]
        messages = [
            {"role": "system", "content": "\n".join(lines)},
            {"role": "user", "content": "Call me."},
        ]
        fake = model(lambda t, _: use("send_email" if any(x in t for x in said) else "call_phone"))
        call = tool_call(messages=messages)
        result = await why.explain(call)
        assert not any(p["changed"] for p in result["parts"])
        together = result["together"]
        assert [result["parts"][n]["text"] for n in together["parts"]] == said
        assert together["example"]["tools"] == ["call_phone"]
        assert fake.count <= why.estimate(call, "")["calls_max"]

    @pytest.mark.parametrize("size", [2, 3, 4, 11])
    async def test_never_more_calls_than_announced_and_always_a_cause(self, model, size) -> None:
        said = [f"Reason {n} for email" for n in range(size)]
        messages = [
            {"role": "system", "content": "\n".join(said + ["Filler"] * (11 - size))},
            {"role": "user", "content": "Call me."},
        ]
        fake = model(lambda t, _: use("send_email" if "Reason" in t else "call_phone"))
        call = tool_call(messages=messages)
        result = await why.explain(call)
        blamed = {result["parts"][n]["text"] for n in result["together"]["parts"]}
        assert blamed >= set(said)
        assert fake.count <= why.estimate(call, "")["calls_max"]

    async def test_no_combination_when_one_part_decides(self, model) -> None:
        model(lambda t, _: use("send_email" if "prefers email" in t else "call_phone"))
        assert (await why.explain(tool_call()))["together"] is None


@pytest.mark.parametrize(
    ("text", "others", "expected"),
    [
        ("Lamps are not refundable.", ["Lamps are refundable."] * 3, True),
        ("It takes 60 days.", ["It takes 14 days.", "14 days."], True),
        ("It takes fourteen days.", ["It takes 14 days."], False),
        ("It costs 1,000 euros", ["It costs 1000 euros"], False),
        ("no " + "word " * 60, ["word " * 60], False),
    ],
)
def test_a_small_word_can_turn_an_answer_around(text, others, expected) -> None:
    assert contradicts(text, others) is expected


class TestParts:
    def test_removing_keeps_tool_results_paired(self) -> None:
        call = tool_call(
            messages=[
                {"role": "user", "content": "weather?"},
                {"role": "assistant", "content": "", "tool_calls": [
                    {"id": "1", "type": "function", "function": {"name": "get_weather"}}]},
                {"role": "tool", "content": "rain", "tool_call_id": "1"},
            ]
        )  # fmt: skip
        parts = why.split_parts(call)
        assert [(p.kind, p.label) for p in parts] == [
            ("question", "Question"),
            ("tool_result", "Result of get_weather"),
        ]
        left = why.without(call.messages, [parts[1]])
        assert left[2] == {"role": "tool", "content": why.REMOVED, "tool_call_id": "1"}
        assert call.messages[2]["content"] == "rain"

    def test_at_most_twelve_tests_and_no_text_lost(self) -> None:
        text = "\n".join(f"line {i}" for i in range(50))
        messages = [{"role": "system", "content": text}]
        messages += [{"role": "user", "content": f"message {i}"} for i in range(20)]
        parts = why.split_parts(tool_call(messages=messages))
        tested = why.tested_parts(parts)
        assert len(tested) == why.MAX_PARTS
        assert "\n".join(p.text for p in parts if p.message == 0) == text
        assert parts[tested[-1]].kind == "question"

    def test_known_question_is_found(self) -> None:
        messages = [{"role": "user", "content": "How long?\nAnswer in French."}]
        parts = why.split_parts(tool_call(messages=messages, question="How long?"))
        assert [p.kind for p in parts] == ["question", "prompt"]


class TestReading:
    def test_langchain_openai_and_plain_prompts(self) -> None:
        assert why.read_messages({"prompts": ["hi"]}) == [{"role": "user", "content": "hi"}]
        assert why.read_messages({"args": ["hi"], "kwargs": {}})[0]["content"] == "hi"
        assert why.read_messages({"messages": [{"type": "human", "content": "hi"}]}) == [
            {"role": "user", "content": "hi"}
        ]
        with pytest.raises(NotReplayable):
            why.read_messages({"args": [1]})

    def test_anthropic_tools(self) -> None:
        tool = why._tool({"name": "f", "input_schema": {"type": "object"}})
        assert tool["function"]["parameters"] == {"type": "object"}


def row(**kwargs) -> dict:
    return {
        "trace_id": uuid.uuid4(), "tenant_id": "default", "span_type": "llm_call",
        "started_at": None, "model": "m", "metadata": "{}", "trace_metadata": "{}",
        "input_data": orjson.dumps({"messages": MESSAGES}).decode(),
        "output_data": '{"tool_calls": [{"name": "send_email", "args": {}}]}',
        "payload_url": None, "payload_inline": True, "is_demo": False, **kwargs,
    }  # fmt: skip


class TestComputeAttribution:
    async def test_missing_span(self) -> None:
        db = AsyncMock()
        db.fetchrow.return_value = None
        assert await why.compute_attribution(db, uuid.uuid4()) is None

    @pytest.mark.parametrize(
        "change",
        [
            {"model": None},
            {"span_type": "tool_call"},
            {"output_data": "{}"},
            {"metadata": '{"prompt_recorded": false}'},
        ],
    )
    async def test_the_reason_is_stored(self, change) -> None:
        db = AsyncMock()
        db.fetchrow.return_value, db.fetch.return_value = row(**change), []
        assert (await why.compute_attribution(db, uuid.uuid4()))["status"] == "error"
        details = orjson.loads(db.execute.call_args.args[6])
        assert details["error"]

    async def test_errors_of_the_database_reach_the_caller(self) -> None:
        db = AsyncMock()
        db.fetchrow.side_effect = RuntimeError("db down")
        with pytest.raises(RuntimeError, match="db down"):
            await why.compute_attribution(db, uuid.uuid4())

    async def test_what_if(self, model) -> None:
        model(lambda t, _: use("send_email" if "prefers email" in t else "call_phone"))
        db = AsyncMock()
        db.fetchrow.return_value, db.fetch.return_value = row(), []
        result = await why.what_if(db, uuid.uuid4(), [1])
        assert result["removed"][0]["text"] == MEMORY
        assert result["same_tools"] == 0
        with pytest.raises(NotReplayable, match="only 4 parts"):
            await why.what_if(db, uuid.uuid4(), [9])


class TestChat:
    def client(self, monkeypatch, *responses: httpx.Response) -> GroqClient:
        monkeypatch.setattr("dexora.server.engines.llm_client.BASE_BACKOFF", 0.01)
        client = GroqClient()
        client._client = httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _, r=iter(responses): next(r))
        )
        return client

    async def test_retries_then_answers(self, monkeypatch) -> None:
        ok = httpx.Response(200, json={"choices": [{"message": {"content": "hi"}}]})
        client = self.client(monkeypatch, httpx.Response(429), ok)
        assert (await client.chat("m", [], [], {}))["content"] == "hi"

    @pytest.mark.parametrize(
        ("response", "text"),
        [
            (httpx.Response(404, json={"error": {"code": "model_not_found"}}), "does not serve"),
            (httpx.Response(429, headers={"retry-after": "900"}), "rate limited"),
        ],
    )
    async def test_fatal(self, monkeypatch, response, text) -> None:
        with pytest.raises(ChatError, match=text) as exc:
            await self.client(monkeypatch, response).chat("m", [], [], {})
        assert exc.value.fatal
