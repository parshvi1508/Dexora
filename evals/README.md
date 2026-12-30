# Evaluation

This page shows how good Dexora is, and how that was measured. Bad results are here too.

Two things are measured: whether **Why?** names the real cause, and whether **Checks** finds unsupported answers.

| Test | Result | State |
|---|---|---|
| Planted causes, 30 prompts written for this test | Why? 97%, word matching 57% | Complete |
| Public questions about documents (HotpotQA) | Why? 52%, word matching **73%** | 192 of 200. The other 8 could not be measured |
| Support conversations from tau-bench | The decision changes without the blamed part: Why? 91%, asking the model for its reason 58% | Complete |
| Checks (RAGTruth) | 4 of 5 alarms were false | Partial run, 68 of 900 |

**Plain text overlap**, or word matching, is the simple rival in these tests. It picks the part of the prompt that shares the most words with the answer.

## Why?

Commit `7c1f74d`, 30 December 2026, `gpt-oss:20b` with Ollama on two Kaggle T4 GPUs. All 30 cases ran and all 30 were scored:

| Cases | Why? | Plain text overlap |
|---|---|---|
| Customer memory (10) | 100% | 10% |
| Rule (10) | 90% | 60% |
| Document (10) | 100% | 100% |
| **All (30)** | **97%** | **57%** |

- In 4 of the 30 cases, **Why?** also blamed a part that was not planted.
- The engine before it (`fd0c8f7`) scored 95% on the same cases. One case more or less is about 3 points, so this is not a clear improvement.
- The score only asks whether the planted part came first. A case where other parts share first place counts less.
- On documents, plain text overlap does just as well, because the answer repeats the words of its source.
- This is one run with one model. An earlier run with `qwen/qwen3.8-27b` stopped at a rate limit after 6 cases: 5 could be scored, and both methods got 4 of them.

The free Groq plan allowed 100 requests a day per model, too few for a full run in one day.

`causes.py` holds 30 made-up calls. Each has one planted line that should decide the outcome: a customer memory, a rule, or the one document with the answer. The other lines are fillers. A call where the model ignores the planted line is left out. A decision that does not repeat, or the answer "not sure", counts as a miss. If the planted part shares first place with others, it gets that share of a point.

**Gate:** the planted part comes first in more than 70% of calls, and more often than with plain text overlap.

```bash
python -m evals.causes --model qwen/qwen3.8-27b --effort none --out causes.json
```

It sends the made-up calls to `XAI_LLM_API_URL`, about 20 to 30 per case with a steady model. Run it again to continue after a stop. The cases are simple and were written by the authors of Dexora, so a good result shows that the method works, not how it does on real agents.

## Why? on a public dataset

**Dexora loses this test.** Commit `7c1f74d`, 31 December 2026, `gpt-oss:20b` with Ollama on two Kaggle T4 GPUs. The run tried all 200 questions. 192 finished: 70 answers did not match the expected one, 1 question could not be split into its paragraphs, and 121 were scored.

| A marked paragraph comes first | Why? | Plain text overlap | Chance |
|---|---|---|---|
| All scored answers (121) | 52% | **73%** | 20% |
| Only questions the model cannot answer without the paragraphs (75) | 70% | **81%** | 20% |
| Only where **Why?** blamed a paragraph (84) | 74% | **81%** | 20% |

- **Plain text overlap won**, by 21 points (95% interval 12 to 30). On the questions that need the paragraphs it won by 11 points (1 to 21).
- **8 questions have no result.** The run tried them, but some of the model calls they need did not finish. They cannot change who wins: with all 8 in its favour, **Why?** would get 55%, and with all 8 against it, plain text overlap would still get 68%.
- **The score of Why? fell from 70% to 52%** since the older engine below. The new engine asks for more evidence before it blames a paragraph, so it names fewer of them. That did not make its picks cleaner here: 50% of the paragraphs it blamed were marked, against 49% before. The two runs scored different answers, so the difference is not exact.
- **The marks say where the answer stands, not what caused it.** Without the paragraphs that **Why?** blamed, the answer changed in 85% of new runs. Without the one that plain text overlap picked, it changed in 31%. The other paragraphs often still held the answer. This comparison favours **Why?**, which may leave out several paragraphs at once.
- If you want to know which paragraph an answer was copied from, match the words. It is better and costs nothing.

### The engine before it

Commit `fd0c8f7`, before ADR-071, 30 December 2026, `gpt-oss:20b` with Ollama on two Kaggle T4 GPUs, 94 minutes. All 200 questions ran, 64 answers did not match the expected one, 136 were scored:

| A marked paragraph comes first | Why? | Plain text overlap | Chance |
|---|---|---|---|
| All scored answers (136) | 70% | **81%** | 20% |
| Only where **Why?** blamed a paragraph (110) | 86% | 83% | 20% |

- **Plain text overlap won**, by 11 points (95% interval 3 to 20). A short answer copied from a paragraph is easy to find by its words, and that needs no model calls.
- In 26 of the 136, **Why?** blamed no paragraph. Either the model knew the answer anyway, or several paragraphs each sufficed. This run could not tell them apart, so the benchmark now asks each question without any paragraph too.
- Of all paragraphs **Why?** blamed, 49% were marked. A likely reason, not yet confirmed: an answer in other words, such as "Bowie" for "David Bowie", counted as a changed answer. The engine no longer does that.

`hotpot.py` uses [HotpotQA](https://hotpotqa.github.io) (distractor setting, validation split). Each question comes with 10 Wikipedia paragraphs, and annotators marked the 2 that hold the answer. The model answers from the paragraphs, and the paragraph **Why?** puts first should be a marked one. If several share first place, the score is the share of marked ones among them. When paragraphs decide only together, they share first place (`only_together` counts these cases).

- **`why_top_is_marked`**: over all answers that were right. A decision that does not repeat, the answer "not sure", or no blamed paragraph counts as a miss.
- **`text_overlap_top_is_marked`**: the same for the paragraph that shares most words with the answer.
- **`chance`**: 0.2, a paragraph picked at random.
- **`needs_paragraphs`**: the same scores for the questions that the model gets wrong without any paragraph. Only there must one of them be the cause.
- **`answer_changes_without_blamed`** and **`answer_changes_without_overlap_pick`**: new runs without the paragraphs that **Why?** blamed, or without the one that text overlap picks. How often does the answer change? This asks for a cause, while the marks only say where the answer stands.

A model may know an answer without the paragraphs. Then none of them is the cause, and blaming none is right, although it counts as a miss here. The first score is therefore a lower bound.

```bash
python -m evals.hotpot --model openai/gpt-oss-20b --cases 50 --out hotpot.json
```

The easiest way is [notebooks/kaggle_why_benchmarks.ipynb](../notebooks/kaggle_why_benchmarks.ipynb): it runs both benchmarks on a free Kaggle GPU.

One case takes about 30 to 50 calls to `XAI_LLM_API_URL`. The questions are read from huggingface.co and not stored here. Run it again to continue after a stop. The questions are a fixed random sample, so nobody can pick the good ones. The 600 or so questions that were used while the engine was built are left out. `--shard 0/2` and `--shard 1/2` split a run over two GPUs.

## Why? on support conversations

Commit `7c1f74d`, 31 December 2026, `gpt-oss:20b` with Ollama on two Kaggle T4 GPUs. All 60 cases ran and 57 could be explained. In 2 the decision did not repeat, and in 1 the answer was "not sure".

How often does the decision change in new runs, when the part that a method picked is left out?

| Method | All (57) | 95% interval | Only tool calls (26) |
|---|---|---|---|
| **Why?** | **91%** | 83 to 97 | **81%** |
| Ask the model for its reason | 58% | 45 to 70 | 35% |
| Plain text overlap | 52% | 39 to 64 | 27% |
| A random part | 31% | 20 to 43 | 9% |

- **Why?** picked a part in 52 of the 57 cases. The other 5 count as 0. When it did pick a part, the decision changed 99% of the time.
- The lead over asking the model is 33 points, with an interval of 21 to 46.
- **It misses some causes.** A part that **Why?** called harmless still changed the decision in 23% of the new runs. So "harmless" means "we saw no clear effect", not "it has no effect".
- This is one run with one model.

`agents.py` takes random moments from recorded conversations of [tau-bench](https://github.com/sierra-research/tau-bench): support agents of a shop and an airline, with their own rules and tools. The customers are simulated. Nobody marked the causes. So the test removes the blamed part in new runs and looks whether the decision changes. It does the same with parts that other methods pick: the model is asked for its reason, words are matched, and one part is drawn at random.

This test favours **Why?**, because **Why?** picks parts in a similar way. It shows whether a cause holds up when you repeat it. It does not show that a person would name the same cause.

```bash
python -m evals.agents --model openai/gpt-oss-20b --cases 60 --out agents.json
```

## Checks

**No complete result yet.** Until a full run on RAGTruth is recorded here, do not quote an accuracy for Dexora.

Partial run, 68 of 900 items, 11 of them hallucinated (30 December 2026, `openai/gpt-oss-120b`): AUROC 0.71 (95% interval 0.54 to 0.84), below the gate. It caught 10 of 11 hallucinated answers, but also flagged 37 of 57 good ones. Precision is 0.21: four of five flags were false alarms.

### Gate

AUROC of at least 0.75 on the RAGTruth QA test split, from a run with `"complete": true`.

### Smoke set

`smoke.jsonl` holds 12 hand-written cases: supported, contradicted, invented detail, wrong number, refusal, prompt injection, multiple documents. It shows that the judge works at all. It is not a benchmark, and its scores say nothing about accuracy.

```bash
python -m evals.run_eval --data evals/smoke.jsonl --out smoke_results.json
```

The run sends every question, document and answer to `JUDGE_API_URL`, using the `JUDGE_*` settings from the environment. It does not need `JUDGE_ENABLED`.

### RAGTruth

1. Download `response.jsonl` and `source_info.jsonl` from the `dataset` folder of [ParticleMedia/RAGTruth](https://github.com/ParticleMedia/RAGTruth).
2. Convert them. The defaults are the QA task and the test split.

   ```bash
   python -m evals.ragtruth --responses response.jsonl --sources source_info.jsonl --out ragtruth_qa.jsonl
   ```
3. Try a random sample, then run everything.

   ```bash
   python -m evals.run_eval --data ragtruth_qa.jsonl --limit 50 --out sample.json
   python -m evals.run_eval --data ragtruth_qa.jsonl --concurrency 2 --out ragtruth_results.json
   ```

Each finished item is saved to `<out>.items.jsonl`. Run the same command again to continue after a stop or to retry failed items. Saved items are ignored when the judge model, URL or detector code changes. The run waits when the server sends a rate limit, and stops if the wait is longer than five minutes.

On 30 December 2026 the [Groq limits page](https://console.groq.com/docs/rate-limits) listed 8,000 tokens a minute, 100 requests and 200,000 tokens a day for `openai/gpt-oss-120b`. The limits apply to the organisation, so more keys do not raise them. An item of this set used about 2,900 tokens, so one day covers about 68 items, and a wait after every few items is normal.

### Reading the results

- **Risk score:** `1 - (supported + 0.5 * unverified) / total claims`. An answer without claims has risk 0.
- **AUROC:** the chance that a hallucinated answer gets a higher risk than a clean one. 0.5 is guessing.
- **`at_threshold`:** precision, recall, F1 and false positive rate when every answer with a risk above `--threshold` is flagged. The default 0 flags any answer that is not fully supported. If you tune the threshold, tune it on the train split.
- **`*_ci95`:** bootstrap 95% interval. Answers to the same question are resampled together.
- **`counts` and `failures`:** items the judge failed on are listed here and left out of every metric. They are never scored as a guess.

RAGTruth labels an answer as hallucinated when annotators marked at least one span. This includes spans that are true but missing from the context, because Dexora checks support by the documents and not truth.
