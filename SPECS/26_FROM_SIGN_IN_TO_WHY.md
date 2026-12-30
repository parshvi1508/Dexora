# 26: From sign-in to "Why?" in five minutes

SPEC 25 is still the product: a causal debugger for AI agents. This file adds the way in. It changes
one line of SPEC 21 and 24, "no user accounts". Where it disagrees with an older file, this one wins.

## The test for every feature
Does it help someone go from a wrong decision to the part of the prompt that caused it, or keep that
decision from coming back? If not, it is out of scope.

## 1. Sign in (ADR-069)
- **GitHub** when `GITHUB_CLIENT_ID` and `GITHUB_CLIENT_SECRET` are set. No password, no email scope.
- The first sign-in makes a private workspace, which is a tenant named `gh-<GitHub user id>`.
- A browser session is an API key that expires, held in an HttpOnly cookie. Isolation is therefore the
  one of ADR-067, with no second code path.
- People make and revoke their own keys for apps and MCP on the Connect page.
- A person can delete the workspace and everything in it.
- `DEXORA_ADMIN_KEY` keeps working. A self-hosted server needs no GitHub app.

## 2. Own model key
- **Why?** in a workspace uses the model key of that workspace, never the server's.
- Providers come from a fixed list, so that a workspace cannot make the server call any address.
- Keys are encrypted with `SECRET_KEY` and never sent back to the browser.
- Checks also run with that key, when the provider is the one of `JUDGE_API_URL`.

## 3. Demo
- The demo opens the last recorded run of the demo agent with its explanation, also without signing in.
  It is a real run on a real model, repeated once a day and labelled with its time. A run without a
  cause never replaces it. No free quota lasts for every visitor, and a demo that fails shows nothing.
- "Run it live now" makes a new run, which the model may decide differently.
- A visitor gets a guest workspace that is deleted after a day.
- The server pays, so `DEMO_CALLS_PER_DAY` limits model calls, for one workspace and for all. The
  limit is counted in the database before each call. Only runs the server itself made can use it.

## 4. Cost before the click
The page shows how many model calls **Why?** will make, about how many tokens, a price when the list
price of the model is known, and whose key pays.

## 4a. What Why? compares
- **Tools by name, then by argument.** Numbers, ids and short values must be equal. Longer text counts
  as different below 40% common words or with other numbers. An argument that already differs between
  unchanged runs is not compared.
- **Parts that hide each other.** When no part decides alone, all context is removed. If that changes
  the decision, the group is halved until few parts are left, with at most 12 extra single runs.
- **Doubts are said**: a redacted or cut prompt, a temperature that was not recorded, an argument that
  the repeats do not give, a cause that is the result of an earlier step.
- Not tested: tool descriptions, and causes across steps.

## 4b. Explanations and money
- A requested explanation is a row in Postgres (`why_jobs`) until its result is stored. After a restart
  the server starts it again, at most 3 times. A failed attempt never hides an earlier explanation.
- `WORKSPACE_CALLS_PER_DAY` limits the repeated calls of one workspace, counted before each call.

## 5. Import from Langfuse
- Reads the latest runs with a project's API keys. The keys are used once and not stored.
- Importing again adds only new runs. Only the hosts in `LANGFUSE_URLS` are called.
- A model call without its messages is imported, but cannot be explained. The result says how many can.

## 6. Tests
- From a cause, **Keep as a test** saves the call without that part, and the decision that is right.
- The right decision is a tool, the value of an argument, or words in the answer.
- A test repeats the call 3 times and passes only when every run is right.
- `dexora test` runs all of them and exits with 1 when one fails, for CI. `--system FILE` tries a new
  system prompt, `--model` another model.

## 7. Public benchmark
`evals/hotpot.py`: HotpotQA (distractor setting) marks which 2 of 10 paragraphs hold the answer. The
paragraph that **Why?** names must be one of them. The baseline is word overlap.
Who&When is not used: it asks which *step* of a long run failed, and Dexora explains one step.

## Not in this version
Teams of several people, roles, other sign-in providers, import from Phoenix, causes across steps.

## Limits of a signed-up workspace
`WORKSPACE_MB_PER_DAY` of recorded data, no webhook, no automatic explanations.

## Gate
A new person signs in, adds a key, records or imports a run and sees a cause within five minutes.
