# ADR-035: RAG Prompt Segment Decomposition

## Context
LangChain RetrievalQA sends prompts in `System: {instructions}\n----------------\n{retrieved_docs}\nHuman: {query}` format. Without decomposition, the system instructions and retrieved documents merge into one "system" segment, hiding whether the model relied on its instructions or the retrieved context.

## Decision
Parse the RAG separator (`----------------`) to split system prompts into `system_instructions` and `retrieved_context` segments. Combined with the `user` segment from `Human:`, this yields 3 segments per LLM span.

## Resulting Segments
| Segment | Content | Typical size |
|---------|---------|-------------|
| `system_instructions` | "Use the following pieces of context..." | ~160 chars |
| `retrieved_context` | RAG-retrieved document chunks | 800 to 1700 chars |
| `user` | The actual user query | 40 to 80 chars |

## Why This Matters
Attribution now answers three distinct questions:
1. **How much did the instructions shape the response?** (system_instructions score)
2. **How much did the retrieved documents drive it?** (retrieved_context score)
3. **How much did the question itself influence it?** (user score)

Expected healthy RAG pattern: `retrieved_context > system_instructions > user`
Anomalous pattern: `user > retrieved_context` (model ignoring context = potential hallucination)

## Generalization
The separator-based splitting is specific to LangChain RetrievalQA. Other frameworks may use different formats. The parser falls back to role-based splitting for non-RAG prompts.

| Gain | Cost |
|------|------|
| Separates instruction adherence from context reliance | Coupled to LangChain prompt format |
| Enables RAG-specific monitoring (context ignored?) | Requires maintaining parser for format changes |
| 3 segments = higher confidence scores (ADR-033) | Separator heuristic may misfire on other formats |
