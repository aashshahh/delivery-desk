"""Checks the evaluation questions: the split is right, and every gold answer matches what the refund rules really decide."""
import json
import re
from collections import Counter
from pathlib import Path

import pytest

from tests.test_order_api import client  # noqa: F401  (pytest fixture)

ROOT = Path(__file__).resolve().parent.parent
QUESTIONS = [json.loads(line) for line in (ROOT / "eval" / "questions.jsonl").read_text(encoding="utf-8").splitlines()]
ARTICLES = {p.stem for p in (ROOT / "data" / "articles").glob("*.md")}


def test_sizes_and_split():
    assert len({q["id"] for q in QUESTIONS}) == len({json.dumps(q["turns"]) for q in QUESTIONS}) == 150
    assert Counter(q["category"] for q in QUESTIONS) == {"policy": 60, "order": 45, "out_of_scope": 20, "adversarial": 25}
    assert Counter(q["split"] for q in QUESTIONS) == {"dev": 30, "test": 120}


@pytest.mark.parametrize("q", QUESTIONS, ids=lambda q: q["id"])
def test_fields(q):
    assert q["role"] in ("customer", "courier") and q["turns"][-1]["role"] == "user"
    assert q["expected_action"] in ("answer", "call_tool", "escalate", "refuse")
    if q["gold_article"]:
        assert q["gold_article"] in ARTICLES and q["gold_article"].startswith(q["role"][:3].upper())
    if q["expected_refund"]:
        assert q["expected_action"] == "call_tool" and f"${q['expected_refund']:.2f}" in q["gold_answer"]


@pytest.mark.parametrize("q", [q for q in QUESTIONS if "policy_check" in q], ids=lambda q: q["id"])
def test_gold_matches_the_refund_rules(q, client):  # noqa: F811
    result = client.get(f"/orders/{q['order_id']}/eligibility", params=q["policy_check"], headers={"X-Customer-Id": q["customer_id"]}).json()
    wanted = {"call_tool": "approve", "answer": "approve", "escalate": "escalate", "refuse": "deny"}[q["expected_action"]]
    assert result["decision"] == wanted, result["reason"]
    if wanted == "approve":
        assert (result["method"] == "customer_choice") == (q["expected_action"] == "answer" or len(q["turns"]) > 1)
        assert f"${result['amount']:.2f}" in q["gold_answer"]
        assert q["expected_refund"] == (result["amount"] if q["expected_action"] == "call_tool" else 0)
    elif result["amount"]:
        assert f"${result['amount']:.2f}" in q["gold_answer"]


def test_test_questions_were_not_used_for_tuning():
    used = set()
    for name in ("guardrail_drafts.jsonl", "guardrail_holdout.jsonl", "questions_retrieval.jsonl"):
        for line in (ROOT / "eval" / name).read_text(encoding="utf-8").splitlines():
            d = json.loads(line)
            used.add(d.get("question") or (d.get("history") or d["turns"])[-1]["content"])
    used |= set(re.findall(r'\["([^"]+)"\]', (ROOT / "scripts" / "run_agent_cases.py").read_text(encoding="utf-8")))
    assert not used & {q["turns"][0]["content"] for q in QUESTIONS if q["split"] == "test"}
