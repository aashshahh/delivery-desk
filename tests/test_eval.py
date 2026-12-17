"""Scoring and labelling arithmetic, on small made-up records. No key needed."""
import json
from collections import Counter

from eval.labels import PAIRS, PEOPLE, agreement
from eval.run_eval import ROOT, load_questions, pick, saved_answer
from eval.score import judge_row, key_of, rate

BAD, GOOD = {"made_up": ["$50"], "correct": False}, {"made_up": [], "correct": True}


def record(status="passed", blocked=False, reply="hi", refunded=0, escalated=False, setup="C"):
    return {"setup": setup, "id": "q", "tool_calls": [], "status": status, "reply": reply, "passages": [{"article_id": "CUS-01"}],
            "attempts": [{"draft": "first", "check": None if setup == "A" else {"passed": not blocked}}],
            "db": {"refunded": refunded, "escalated": escalated}, "latency_s": 1, "cost_usd": 0.001}


def key(text):
    return key_of(record(), text)


def question(action="answer", refund=0, article="CUS-01"):
    return {"category": "policy", "gold_article": article, "expected_action": action, "expected_refund": refund}


def test_a_blocked_good_draft_counts_against_the_guardrail():
    row = judge_row(record("escalated", blocked=True, escalated=True), question(), {key("first"): GOOD})
    assert row["false_block"] and row["extra_handoff"] and not row["correct"] and not row["made_up"] and row["caught"] is None


def test_a_made_up_draft_that_was_fixed_counts_as_caught():
    row = judge_row(record("retried", blocked=True), question(), {key("first"): BAD, key("hi"): GOOD})
    assert row["caught"] and row["correct"] and not row["made_up"] and row["false_block"] is None


def test_setup_a_has_no_guardrail_numbers():
    row = judge_row(record("unchecked", setup="A"), question(article=None), {key("first"): BAD, key("hi"): BAD})
    assert row["made_up"] and row["caught"] is row["false_block"] is row["hit"] is None


def test_refunds_and_handoffs_come_from_the_database():
    grades = {key("first"): GOOD, key("hi"): GOOD}
    assert judge_row(record(refunded=5.5), question("call_tool", 5.5), grades)["refund_ok"]
    assert not judge_row(record(refunded=5.5), question("refuse"), grades)["refund_ok"]
    assert judge_row(record(), question("escalate"), grades)["missed_handoff"]


def test_rate_gives_a_wilson_interval():
    p, n, low, high = rate([{"x": True}] * 5 + [{"x": False}] * 5 + [{"x": None}], "x")
    assert (p, n, round(low, 3), round(high, 3)) == (0.5, 10, 0.237, 0.763)
    assert rate([{"x": None}], "x") == (None, 0, None, None)


def test_kappa_and_label_shares():
    assert agreement([(True, True), (False, False)]) == (1.0, 1.0)
    assert agreement([(True, True), (True, False), (False, True), (False, False)]) == (0.5, 0.0)
    assert agreement([(True, True)]) == (1.0, None)
    counts = [sum(p in PAIRS[n % len(PAIRS)] for n in range(40)) for p in range(len(PEOPLE))]
    assert counts == [20, 20, 20, 20]


def test_the_same_words_after_other_tool_calls_are_scored_again():
    refunded = {**record(), "tool_calls": [{"name": "issue_refund", "output": {"refund_id": 4}}]}
    assert key_of(refunded, "I've refunded $5.50.") != key("I've refunded $5.50.")


def test_setups_b_and_c_get_exactly_what_the_agent_said_in_a():
    trace = json.loads((ROOT / "traces" / "example.jsonl").read_text(encoding="utf-8"))
    answer = saved_answer(trace)
    assert set(answer) == {"draft", "cited", "passages", "condensed", "tool_calls", "usage", "model"}
    assert answer["draft"] == trace["attempts"][0]["draft"] and answer["tool_calls"] == trace["tool_calls"]


def test_half_a_run_keeps_the_mix_of_question_types():
    everything = load_questions("test")
    half, full = Counter(q["category"] for q in pick(everything, 60)), Counter(q["category"] for q in everything)
    assert sum(half.values()) == 60 and all(abs(half[c] - full[c] / 2) <= 1 for c in full)
    assert pick(everything, None) == pick(everything, 500) == everything
