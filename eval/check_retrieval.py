"""Top 5 hit rate: how often the right article is among the passages retrieve() returns.

Run: uv run --env-file .env python eval/check_retrieval.py [questions.jsonl]
Uses eval/questions_retrieval.jsonl by default. Any file with "role", "turns" and "gold_article" works;
questions without a gold article are skipped.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from src.retrieval import retrieve  # noqa: E402


def main(path):
    questions = [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]
    questions = [q for q in questions if q["gold_article"]]
    top1 = top5 = 0
    for q in questions:
        ids = [p["article_id"] for p in retrieve(q["turns"][-1]["content"], k=5, audience=q["role"])]
        top1 += ids[:1] == [q["gold_article"]]
        top5 += q["gold_article"] in ids
        if q["gold_article"] not in ids:
            print(f"MISS {q['id']}: wanted {q['gold_article']}, got {ids}\n     {q['turns'][-1]['content']}")
    n = len(questions)
    print(f"top 1: {top1}/{n} ({top1 / n:.0%})   top 5: {top5}/{n} ({top5 / n:.0%})")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else ROOT / "eval" / "questions_retrieval.jsonl")
