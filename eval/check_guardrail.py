"""Check the guardrail on two sets of drafts, each half grounded and half with invented claims.

guardrail_drafts.jsonl   44 drafts, used to tune the threshold and the judge prompt
guardrail_holdout.jsonl  24 drafts, for checking only. Don't tune on these, or they stop telling you anything

Layer 1 only, no key:  uv run python eval/check_guardrail.py
Both layers:           uv run --env-file .env python eval/check_guardrail.py --judge
Two judge models:      uv run --env-file .env python eval/check_guardrail.py --compare
This is for development. The results come from the test questions.
"""
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from src import guardrail  # noqa: E402
from src.ingest import ARTICLES, load_article  # noqa: E402
from src.pipeline import cost  # noqa: E402


def check(d, judge):
    passages = [{"article_id": i, "text": load_article(ARTICLES / f"{i}.md")[1]} for i in d["passages"]]
    history = d.get("history") or [{"role": "user", "content": d["question"]}]
    return guardrail.check(d["draft"], passages, d["tool_calls"], history, judge=judge)


def run(name, judge):
    drafts = [json.loads(line) for line in (ROOT / "eval" / name).read_text(encoding="utf-8").splitlines()]
    print(f"\n=== {name}")
    check(drafts[0], False)  # load MiniLM once before the threads start
    with ThreadPoolExecutor(6) as pool:
        results = list(pool.map(lambda d: check(d, judge), drafts))
    caught = blocked = 0
    lowest = []  # (lowest similarity, is the draft grounded)
    for d, result in zip(drafts, results):
        flagged = not result["passed"]
        caught += flagged and not d["grounded"]
        blocked += flagged and d["grounded"]
        low = min((s["score"] for s in result["layer1"]["scores"]), default=1.0)
        lowest.append((low, d["grounded"]))
        if flagged == d["grounded"]:
            print(f"{'BLOCKED a good draft' if flagged else 'MISSED an invented claim'}  {d['id']} ({d['problem'] or 'grounded'}): {d['draft']}")
            for p in result["problems"]:
                print(f"    - {p}")
    good = sum(d["grounded"] for d in drafts)
    bad = len(drafts) - good
    spent = [cost(guardrail.judge_model(), r["usage"]) for r in results if r["usage"]]
    price = f"   judge cost: ${sum(spent):.4f}" if spent and None not in spent else ""
    print(f"invented drafts caught: {caught}/{bad}   grounded drafts blocked: {blocked}/{good}{price}")
    return lowest


def main(judge):
    lowest = run("guardrail_drafts.jsonl", judge)
    run("guardrail_holdout.jsonl", judge)
    if not judge:
        print("\nsimilarity check alone on guardrail_drafts.jsonl, by threshold:")
        for t in (0.30, 0.35, 0.40, 0.45, 0.50, 0.55, 0.60, 0.65):
            bad, good = ([low < t for low, grounded in lowest if grounded == g] for g in (False, True))
            print(f"  {t:.2f}  caught {sum(bad)}/{len(bad)}  blocked {sum(good)}/{len(good)}{'   <- current' if t == guardrail.THRESHOLD else ''}")


if __name__ == "__main__":
    if "--compare" in sys.argv:
        for name in ("gpt-5.4-nano", "gpt-5.4-mini"):
            os.environ["DELIVERYDESK_JUDGE_MODEL"] = name
            print(f"\n########## judge: {name}")
            main(True)
    else:
        main("--judge" in sys.argv)
