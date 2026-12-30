# System design

This page explains how Dexora is built. You can read it without knowing the code.

## The big picture

Dexora is one web server with one database. The server gives you the web page and the API. It also does the slow work in the background.

```mermaid
flowchart TD
    SDK["Python SDK in your agent"] --> API
    LF["Import from Langfuse"] --> API
    TRY["Try a prompt page"] --> API
    API["Dexora server: API and web page"] -- "saves runs and jobs" --> DB[("Postgres")]
    API -. "live updates, optional" .-> REDIS[("Redis")]
    DB -- "next job" --> WORK["Background workers in the same server: Why? and Checks"]
    WORK -- "saves results" --> DB
    WORK -- "asks the model again" --> LLM["Model provider, for example Groq"]
```

Three words come up again and again:

- A **run** is one job that your agent did, from start to end. The code calls it a trace.
- A **step** is one thing inside a run, such as a model call or a tool call. The code calls it a span.
- A **part** is one line, sentence, document or tool result inside a prompt.

## How a run gets into Dexora

```mermaid
sequenceDiagram
    participant A as Your agent
    participant S as Dexora SDK
    participant P as API
    participant D as Postgres
    participant W as Web page
    A->>S: A step is finished
    S->>S: Hide emails, keys and similar patterns
    S->>P: Send the run in the background
    alt The server answers
        P->>D: Save the run and its steps
        P-->>W: A new run is here
    else The server is down
        S->>S: Keep the run in memory and try again later
    end
```

The SDK must never break or slow down your agent. So it sends in the background, and it keeps a limited number of runs in memory when the server is down. If your program stops at that moment, those runs are lost.

## How Why? works

This is the heart of Dexora. The code is in [why.py](../dexora/server/engines/why.py).

```mermaid
flowchart TD
    S["Load the recorded model call"] --> P["Split the prompt into at most 12 parts"]
    P --> C["Run the full prompt 3 times"]
    C --> R{"Does the recorded decision come back?"}
    R -- "No" --> N["Result: does not repeat"]
    R -- "Yes" --> O["Leave out each part once"]
    O --> X{"Did the decision change?"}
    X -- "No part changed it" --> G["Leave out several parts together"]
    X -- "Yes" --> M["Run that part more often, and the full prompt too"]
    M --> F{"Could it be chance?"}
    G --> F
    F -- "Less than 2 in 100" --> K["Result: this is a cause"]
    F -- "Maybe" --> U["Result: not sure"]
    K --> Z["In a long part, search for the sentence that matters"]
```

**Why does it run the full prompt first?** Because a model can change its mind for no reason. If the full prompt already gives different answers, a changed answer without one part proves little.

**What is a changed decision?** Another tool, or other important arguments for the same tool. The same answer in other words does not count.

**What if two parts say the same thing?** Then taking out one of them changes nothing, because the other one still works. So Dexora also takes out several parts together, and then looks for the smallest group that matters.

**Why 2 in 100?** A prompt has up to 12 parts, so there are 12 chances to blame the wrong one by luck. A strict limit keeps wrong blame rare. The price is that Dexora says "not sure" more often. [ADR-071](../decisions-tradeoffs/ADR-071-blame-only-beyond-chance.md) has the numbers.

## What happens when you click

An explanation takes from some seconds to a few minutes. So a click only makes a job, and a worker does it.

```mermaid
sequenceDiagram
    participant U as You
    participant P as API
    participant D as Postgres
    participant W as Why? worker
    participant M as Model provider
    U->>P: Find out why
    P->>D: Save a job
    P-->>U: Accepted
    W->>D: Take the next job
    loop 15 to 30 times, sometimes more
        W->>M: The prompt without one part
        M-->>W: A decision
    end
    W->>D: Save the result
    U->>P: Is it ready?
    P-->>U: The cause
```

The job is in Postgres, so it is not lost when the server restarts. Another worker takes over a job when its worker stops sending signs of life.

Redis is optional. With it, the page updates live, and a failed run can be explained without a click.

## Who pays for the model calls

```mermaid
flowchart TD
    Q["A model call is needed"] --> A{"Is it the demo, or a visitor without a key?"}
    A -- "Yes" --> B["The server pays, inside a small daily limit"]
    A -- "No" --> C{"Does the workspace have its own key?"}
    C -- "Yes" --> D["The workspace pays"]
    C -- "No" --> E{"Did the person sign in with GitHub?"}
    E -- "Yes" --> F["Ask for a model key"]
    E -- "No, a team with a key of this server" --> G["The server pays, inside the limit of the workspace"]
```

Model keys are encrypted before they are saved.

## How data is kept apart

Every run, step, test and key belongs to one workspace. The code calls it a tenant. Every request reads only the rows of its own workspace. If you ask for a run of somebody else, the answer is "not found".

| Who | How they get in | What they can do |
|---|---|---|
| Visitor | The demo button | Use a workspace for one day |
| Person | Sign in with GitHub | Own a workspace, or join one as member or viewer |
| Program | An ingest key | Only send runs |
| Team or operator | An admin key | Read and change everything in that workspace |

The person who runs the server can read its whole database. Runs are saved as plain text. If your data is private, [run your own server](setup.md).

## What is in the database

| Tables | What they hold |
|---|---|
| `traces`, `spans` | Runs and their steps |
| `attributions`, `why_jobs` | Explanations, and the jobs that make them |
| `decision_tests` | Decisions that must stay right |
| `hallucination_checks` | Claims in an answer that the documents do not support |
| `drift_baselines`, `drift_alerts` | Whether an agent still uses its tools as before |
| `users`, `workspace_members`, `workspace_invites`, `workspace_settings` | People and teams |
| `api_keys`, `model_keys`, `daily_usage` | Keys and daily limits |
| `demo_recording` | The demo run that every visitor sees |

## Where things are in the repository

| Folder | What is in it |
|---|---|
| `dexora/sdk` | The part that you install in your agent |
| `dexora/server/api` | What the web page and other programs can ask for |
| `dexora/server/engines` | The thinking: Why?, checks, drift, model advice |
| `dexora/server/core` | Database, Redis, sign-in, settings |
| `dexora/mcp_server.py` | The connection for coding agents |
| `frontend` | The web page, in plain HTML, CSS and JavaScript |
| `migrations` | The database tables, step by step |
| `evals` | The benchmarks and their results |
| `tests` | Automatic tests |
| `decisions-tradeoffs` | Why things are the way they are |

## The main choices

| Choice | Instead of | Because | It costs |
|---|---|---|---|
| Asking the same model again | Asking the model for its reason | A model can give a reason that is not the real one | Many model calls |
| One server that also does the slow work | A separate worker system such as Celery | It fits on a free host and a small laptop | A very busy server would need more |
| Postgres for the jobs | Redis for the jobs | A job that costs money must survive a restart | A little more work for the database |
| Plain JavaScript | A framework such as React | No build step | Larger pages are harder to write |
| "Not sure" as an answer | Always naming a cause | A wrong cause wastes your time | Sometimes you get no answer |

All decisions, with the older ones that changed, are in [decisions-tradeoffs](../decisions-tradeoffs/README.md).
