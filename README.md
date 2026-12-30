# Dexora

**Your AI agent did the wrong thing. Dexora finds the line in the prompt that caused it.**

[Try it now](https://dexora.parshvi.tech). You need no account and no install. The free server sleeps when nobody uses it, so the first page can take a minute.

## The problem

An AI agent reads a prompt and then picks a tool. The prompt holds rules, memories and documents. When the agent picks the wrong tool, you have to guess which of them was the reason.

You can ask the model for its reason. But the reason it gives is not always the real one.

## What Dexora does

Dexora runs an experiment. It takes one part out of the prompt and asks the same model again. If the decision changes, that part mattered.

Here is an example. A customer asks for a phone call. The agent sends an email.

| Prompt | What the agent does |
|---|---|
| The full prompt | Sends an email |
| Without "Office hours are 9 to 5" | Sends an email |
| Without "This customer must only be contacted by email" | **Calls the customer** |

So the old memory about email was the cause.

## How it works

```mermaid
flowchart TD
    A["Your agent makes a wrong decision"] --> B["Ask Why?"]
    B --> C["Ask the model again with the same prompt"]
    C --> D{"Same decision?"}
    D -- "No" --> E["Stop. The decision does not repeat, so blame nothing"]
    D -- "Yes" --> F["Take out one part and ask again. Do this for every part"]
    F --> G{"Did the decision change more often than chance explains?"}
    G -- "Yes" --> H["This part is a cause"]
    G -- "Not clear" --> I["Say: not sure"]
    G -- "No" --> J["This part did not matter"]
    H --> K["Change the prompt and run it 3 times"]
    K --> L["Save the right decision as a test"]
```

Models are a little random. That is why Dexora also repeats the full prompt, and uses a statistical test (Fisher's exact test) before it blames a part.

## Try it

1. Open the [live site](https://dexora.parshvi.tech) and choose **Explore the demo**. A short guide shows you a real mistake and its cause.
2. Open **Try a prompt**. Paste your own prompt, what the user asked, and your tools.
3. Choose **Run it**, then **Find out why**.
4. Change the prompt under **Fix it**, and see what the agent does now.
5. Save the right decision as a test.

Do not paste secrets or data of real people into the live site.

## Use it with your own agent

```bash
pip install dexora
```

```python
from dexora import init, trace

init(endpoint="https://your-dexora-server", api_key="dxr_YOUR_KEY", agent_name="my-agent")


@trace(span_type="llm_call")
def choose(model, messages, tools):
    return client.chat.completions.create(model=model, messages=messages, tools=tools)
```

Every call of `choose` now shows up in Dexora, and you can ask **Why?** on it. Dexora also works with LangChain, LangGraph, OpenTelemetry and Langfuse, and coding agents can use it over MCP. The [guide](https://github.com/parshvi1508/Dexora/blob/master/docs/guide.md) shows how.

## How good is it?

It was tested with 30 prompts that have one planted cause each. Dexora put the right part first in **97%** of them. Matching words between the prompt and the answer found **57%**.

Please read that number with care. The 30 prompts were written for this test, and it used one model. On 57 decisions from simulated support conversations ([tau-bench](https://github.com/sierra-research/tau-bench)), leaving out the part that Dexora blamed changed the decision in **91%** of new runs. When the model was simply asked for its reason, that part changed it in **58%**. This test looks for causes in a way that is close to how Dexora works, so it favours Dexora.

On public questions about documents, an older version of Dexora lost to word matching, 70% to 81%. All results, also the bad ones, are in [evals](https://github.com/parshvi1508/Dexora/blob/master/evals/README.md).

## What it cannot do

- **It explains one decision at a time.** If a mistake grows over many steps, you have to follow it step by step.
- **It costs model calls.** One explanation often needs 15 to 30 calls.
- **It needs the same model.** Your server must be able to call the model that your agent used.
- **It is young.** This is an early version, and few people have used it.

Dexora is not the only tool with this idea. [runtape](https://pypi.org/project/runtape/) does something close on the command line. Dexora does it in the browser, and teams can share a workspace.

## Read more

| Page | What you find there |
|---|---|
| [Guide](https://github.com/parshvi1508/Dexora/blob/master/docs/guide.md) | Connect your agent, save tests, invite your team, all limits |
| [Setup](https://github.com/parshvi1508/Dexora/blob/master/docs/setup.md) | Run your own server, settings, security, common problems |
| [System design](https://github.com/parshvi1508/Dexora/blob/master/docs/architecture.md) | How the parts fit together, with diagrams |
| [Deployment](https://github.com/parshvi1508/Dexora/blob/master/DEPLOYMENT.md) | Put it on the internet for free |
| [Evaluation](https://github.com/parshvi1508/Dexora/blob/master/evals/README.md) | How it is measured, and every result |
| [Decisions](https://github.com/parshvi1508/Dexora/blob/master/decisions-tradeoffs/README.md) | What was chosen, what else was possible, and what it costs |

## License

[MIT](https://github.com/parshvi1508/Dexora/blob/master/LICENSE)
