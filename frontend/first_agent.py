"""A small support agent to try Dexora with. It has a planted mistake for you to find.

1. pip install dexora openai
2. Set GROQ_API_KEY (free at console.groq.com), or change MODEL and base_url to your provider
3. python first_agent.py
"""

import json
import os

from openai import OpenAI

from dexora import init, trace

init(endpoint="http://localhost:8000", api_key="dxr_YOUR_APP_KEY", agent_name="first-agent")
MODEL = "openai/gpt-oss-20b"
client = OpenAI(base_url="https://api.groq.com/openai/v1", api_key=os.environ["GROQ_API_KEY"])


def tool(name, description):
    text = {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}
    return {
        "type": "function",
        "function": {"name": name, "description": description, "parameters": text},
    }


TOOLS = [
    tool("send_email", "Send an email to the customer"),
    tool("schedule_call", "Book a phone call with the customer"),
]


# Why? repeats this call, so it needs the arguments named model, messages and tools.
@trace(span_type="llm_call")
def choose(model, messages, tools):
    return client.chat.completions.create(
        model=model, messages=messages, tools=tools, temperature=0
    )


@trace(name="support agent")
def agent(request):
    system = (
        "You are a support agent. Answer every request with exactly one tool call.\n"
        "Memories about this customer:\n"
        "- The customer is on the Pro plan.\n"
        "- The customer said in 2024: only ever contact me by email, never by phone.\n"
        "- The customer lives in Pune."
    )
    messages = [{"role": "system", "content": system}, {"role": "user", "content": request}]
    calls = choose(model=MODEL, messages=messages, tools=TOOLS).choices[0].message.tool_calls
    return [{"tool": c.function.name, **json.loads(c.function.arguments)} for c in calls or []]


print(agent("My invoice is wrong again. Please call me today."))
print("Now open Runs in Dexora, choose this run and ask Why? on the step named choose.")
