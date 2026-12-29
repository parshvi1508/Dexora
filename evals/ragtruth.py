"""Convert the official RAGTruth files to the format of run_eval.

Download response.jsonl and source_info.jsonl from https://github.com/ParticleMedia/RAGTruth
(folder `dataset`), then:

    python -m evals.ragtruth --responses response.jsonl --sources source_info.jsonl --out qa.jsonl

Field names follow the README of that repository. An answer is labelled 1 (hallucinated) when it
has at least one annotated span, including spans marked `implicit_true` (true, but not in the
context) because Dexora checks support by the documents, not truth.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

_PASSAGE = re.compile(r"(?:\A|\n)\s*passage \d+:")


def read_jsonl(path: Path) -> Iterator[dict]:
    with path.open(encoding="utf-8") as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


def to_documents(task: str, info: object) -> tuple[str, list[dict]]:
    """Returns (question, documents) from a `source_info` value."""
    if task == "QA":
        passages = [p.strip() for p in _PASSAGE.split(info["passages"])]
        docs = [{"id": f"passage {i}", "content": p} for i, p in enumerate(passages) if p]
        return info["question"], docs
    text = info if isinstance(info, str) else json.dumps(info, ensure_ascii=False, indent=1)
    return "", [{"id": "source", "content": text}]


def convert(
    responses: Iterator[dict], sources: Iterator[dict], task: str = "QA", split: str = "test"
) -> Iterator[dict]:
    by_id = {s["source_id"]: s for s in sources if s["task_type"] == task}
    for r in responses:
        source = by_id.get(r["source_id"])
        if source is None or r["split"] != split:
            continue
        question, documents = to_documents(task, source["source_info"])
        yield {
            "id": str(r["id"]),
            "group": str(r["source_id"]),
            "dataset": f"RAGTruth/{task}/{split}",
            "question": question,
            "documents": documents,
            "answer": r["response"],
            "label": int(bool(r["labels"])),
            "model": r.get("model"),
            "quality": r.get("quality"),
        }


def main() -> None:
    parser = argparse.ArgumentParser(description="Convert RAGTruth to the run_eval format")
    parser.add_argument("--responses", type=Path, required=True)
    parser.add_argument("--sources", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--task", default="QA", choices=["QA", "Summary", "Data2txt"])
    parser.add_argument("--split", default="test", choices=["train", "test"])
    args = parser.parse_args()

    records = list(
        convert(read_jsonl(args.responses), read_jsonl(args.sources), args.task, args.split)
    )
    with args.out.open("w", encoding="utf-8", newline="\n") as f:
        f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in records)
    print(f"{len(records)} records written to {args.out}")
    print(f"labels:  {dict(Counter(r['label'] for r in records))}")
    print(f"quality: {dict(Counter(r['quality'] for r in records))} (none were dropped)")


if __name__ == "__main__":
    main()
