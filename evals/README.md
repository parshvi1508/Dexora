# Evaluation

Two things are measured: whether **Why?** names the real cause, and whether **Checks** finds unsupported answers.

## Why?

**No result for the current engine yet.** Its rules for blaming a part changed with ADR-071. The gate passed on 30 December 2026 with the engine before that, and before **Why?** compared arguments and combinations: all 30 cases, `gpt-oss:20b` run with Ollama on a Kaggle GPU (two T4), 7 minutes.

| Cases | Why? | Plain text overlap |
|---|---|---|
| Customer memory (10) | 100% | 10% |
| Rule (10) | 90% | 60% |
| Document (10) | 100% | 100% |
| **All (30)** | **97%** | **57%** |

- The score only asks whether the planted part came first. In 7 of the 30 cases **Why?** also blamed other parts. In two of those (rules) they tied with the planted one. In three (documents) an unrelated document was among them.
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

**No result for the current engine yet.** Do not quote the run below for it.

Older engine (commit `819bdeb`, before **Why?** compared combinations and before ADR-071), 30 December 2026, `gpt-oss:20b` with Ollama on Kaggle. 99 of 100 questions ran, 33 answers did not match the expected one, 66 were scored:

| A marked paragraph comes first | Why? | Plain text overlap | Chance |
|---|---|---|---|
| All scored answers (66) | 69% | **83%** | 20% |
| Only where **Why?** blamed a paragraph (53) | 85% | 84% | 20% |

- **Plain text overlap won.** On short answers copied from a paragraph, matching words is as good or better, and needs no model calls.
- In 13 of the 66, **Why?** blamed no paragraph. Two causes are possible, and this run cannot tell them apart: the model knew the answer anyway, or several paragraphs each sufficed.
- Of all paragraphs **Why?** blamed, only 41% were marked.

`hotpot.py` uses [HotpotQA](https://hotpotqa.github.io) (distractor setting, validation split). Each question comes with 10 Wikipedia paragraphs, and annotators marked the 2 that hold the answer. The model answers from the paragraphs, and the paragraph **Why?** puts first should be a marked one. If several share first place, the score is the share of marked ones among them. When paragraphs decide only together, they share first place (`only_together` counts these cases).

- **`why_top_is_marked`**: over all answers that were right. A decision that does not repeat, the answer "not sure", or no blamed paragraph counts as a miss.
- **`text_overlap_top_is_marked`**: the same for the paragraph that shares most words with the answer.
- **`chance`**: 0.2, a paragraph picked at random.

A model may know an answer without the paragraphs. Then none of them is the cause, and blaming none is right, although it counts as a miss here. The first score is therefore a lower bound.

```bash
python -m evals.hotpot --model openai/gpt-oss-20b --cases 50 --out hotpot.json
```

The easiest way is [notebooks/kaggle_why_benchmarks.ipynb](../notebooks/kaggle_why_benchmarks.ipynb): it runs both benchmarks on a free Kaggle GPU.

One case takes about 20 to 40 calls to `XAI_LLM_API_URL`. The questions are read from huggingface.co and not stored here. Run it again to continue after a stop. The questions are a fixed random sample, so nobody can pick the good ones.

# Detector evaluation

**No complete result yet.** Until a full run on RAGTruth is recorded here, do not quote an accuracy for Dexora.

Partial run, 68 of 900 items, 11 of them hallucinated (30 December 2026, `openai/gpt-oss-120b`): AUROC 0.71 (95% interval 0.54 to 0.84), below the gate. It caught 10 of 11 hallucinated answers, but also flagged 37 of 57 good ones. Precision is 0.21: four of five flags were false alarms.

## Gate

AUROC of at least 0.75 on the RAGTruth QA test split, from a run with `"complete": true`.

## Smoke set

`smoke.jsonl` holds 12 hand-written cases: supported, contradicted, invented detail, wrong number, refusal, prompt injection, multiple documents. It shows that the judge works at all. It is not a benchmark, and its scores say nothing about accuracy.

```bash
python -m evals.run_eval --data evals/smoke.jsonl --out smoke_results.json
```

The run sends every question, document and answer to `JUDGE_API_URL`, using the `JUDGE_*` settings from the environment. It does not need `JUDGE_ENABLED`.

## RAGTruth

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

## Reading the results

- **Risk score:** `1 - (supported + 0.5 * unverified) / total claims`. An answer without claims has risk 0.
- **AUROC:** the chance that a hallucinated answer gets a higher risk than a clean one. 0.5 is guessing.
- **`at_threshold`:** precision, recall, F1 and false positive rate when every answer with a risk above `--threshold` is flagged. The default 0 flags any answer that is not fully supported. If you tune the threshold, tune it on the train split.
- **`*_ci95`:** bootstrap 95% interval. Answers to the same question are resampled together.
- **`counts` and `failures`:** items the judge failed on are listed here and left out of every metric. They are never scored as a guess.

RAGTruth labels an answer as hallucinated when annotators marked at least one span. This includes spans that are true but missing from the context, because Dexora checks support by the documents and not truth.
