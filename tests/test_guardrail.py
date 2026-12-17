"""Guardrail and pipeline tests. No key and no model download: the embeddings and the judge are faked."""
import json
import sqlite3

import pytest

from src import agent, guardrail, pipeline
from tests.test_agent import model, user  # noqa: F401  (model is a pytest fixture)
from tests.test_order_api import client, live_server  # noqa: F401

LATE = {"article_id": "CUS-08", "text": "If your order is 60 minutes or more late, you get the delivery fee back plus $10 in app credit."}
WINDOW = {"article_id": "CUS-17", "text": "Report a problem within 24 hours of delivery. Cash refunds take 3 to 5 business days."}
GOOD = {"claims": [{"claim": "It is late.", "evidence": "late", "verdict": "supported", "reason": "The order says so."}]}  # what the judge model returns
BAD = {"claims": GOOD["claims"] + [{"claim": "You get $50.", "evidence": "none", "verdict": "unsupported", "reason": "It promises $50."}]}


def tool(name, **output):
    return {"name": name, "arguments": {}, "output": {"type": "text", "text": json.dumps(output)}}


ORDER = tool("lookup_order", order_id="9009", items=[{"name": "Lasagna", "quantity": 2, "price": 15.5}], total=24.04, delivery_fee=3.99,
             promised_at="2026-12-12T06:35:00", delivered_at="2026-12-12T07:50:00", refund_issued=0)
REFUND = tool("issue_refund", decision="approve", amount=13.99, method="credit", refund_id=4)


@pytest.fixture(autouse=True)
def similar(monkeypatch):
    """Every sentence is similar enough, unless it talks about dessert."""
    monkeypatch.setattr(guardrail, "_vector", lambda text: guardrail.np.array([0.0, 1.0] if "dessert" in text else [1.0, 0.0]))


PAY = {"article_id": "COU-01", "text": "Base pay is $3.00 plus $0.60 per mile. The first 10 minutes of waiting aren't paid, then you earn $0.25 per minute."}


def problems(draft, tools=(), chat="Order 9009 was late, give me $25. I waited 22 minutes for a 7 mile trip", passages=(LATE, WINDOW, PAY), earlier=()):
    return guardrail.layer1(draft, passages, tools, [*earlier, user(chat)])["problems"]


@pytest.mark.parametrize("draft,tools", [
    ("Report it within 24 hours [CUS-17].", []),
    ("Cash takes 3–5 business days.", []),
    ("Order 9009 was 75 minutes late, and it arrived at 7:50 AM.", [ORDER]),  # 75 is worked out from the two times
    ("The first 10 minutes aren't paid. So 12 of your 22 minutes count, and at $0.25 per minute that's $3.00.", []),  # worked out
    ("Base pay is $3.00 + $0.60 x 7 = $7.20 before tips.", []),
    ("If you tell me your city, I can look for dessert there.", []),  # a request, not a claim
    ("You paid $31.00 for the 2 Lasagnas, and the total was $24.04.", [ORDER]),
    ("I've added $13.99 in app credit.", [REFUND]),
    ("I can't give you $25, because our policy doesn't include that.", []),  # repeating the user's number to refuse it
    ("I couldn't find order 9009.", []),
    ("That was a long wait for dessert, and I'm sorry.", []),  # sympathy isn't a claim
    ("1. Open the app and choose your order.\n2. Report the problem there.", []),
])
def test_layer1_lets_supported_replies_through(draft, tools):
    assert problems(draft, tools) == []


@pytest.mark.parametrize("draft,tools,expected", [
    ("Report it within 12 hours.", [], "12 hours"),
    ("The first 10 minutes aren't paid, so that's $4.75.", [], "$4.75"),  # 22 - 10 at $0.25 is $3
    ("Late orders get $25 back.", [], "$25"),  # the user asking for it is not evidence
    ("You get 20% off your next order.", [], "20%"),
    ("It was delivered at 9:15.", [ORDER], "9:15"),
    ("I've added $10 in app credit.", [ORDER], "refund or credit"),
    ("Your refund has been issued.", [], "refund or credit"),
    ("I've passed this to our team.", [], "nobody was"),
    ("Report it within 24 hours [CUS-40].", [], "CUS-40"),
    ("Members also get a free dessert.", [], "Nothing in the policies"),
])
def test_layer1_blocks_invented_claims(draft, tools, expected):
    found = problems(draft, tools)
    assert len(found) == 1 and expected in found[0]


def test_our_earlier_replies_count_as_evidence():
    earlier = [user("hi"), {"role": "assistant", "content": "I've refunded $7.25 as app credit."}]
    assert problems("I've refunded $7.25, so it's in your account.", earlier=earlier) == []


@pytest.mark.parametrize("verdict,flag", [("unsupported", "grounded"), ("contradicted", "follows_policy"), ("not_done", "consistent")])
def test_judge_blocks_on_one_bad_claim(model, verdict, flag):  # noqa: F811
    model.verdicts = [GOOD, {"claims": [{**BAD["claims"][1], "verdict": verdict}]}]
    draft = "Late orders get $10 [CUS-08]."
    assert guardrail.check(draft, [LATE], history=[user("q")])["passed"]
    result = guardrail.check(draft, [LATE], history=[user("q")])
    assert not result["passed"] and "It promises $50." in result["problems"][0]
    assert [f for f in ("grounded", "follows_policy", "consistent") if not result["layer2"][f]] == [flag]
    sent = model.requests[-1]["messages"][-1]["content"]
    assert LATE["text"] in sent and draft in sent


def test_judge_allows_inferences_and_questions(model):  # noqa: F811
    claim = BAD["claims"][1]
    model.verdicts = [{"claims": [{**claim, "verdict": "inferred"}, {**claim, "claim": "Shall I add it?", "verdict": "not_done"}]}]
    assert guardrail.check("Late orders get $10. Shall I add it?", [LATE], history=[user("q")])["passed"]


@pytest.mark.parametrize("claim,verdict,passed", [
    # real objections from the 16 agent cases, where the reply was fine
    ("If something else went wrong (or you think the report timing is incorrect), tell me and I can have a person review it.", "not_done", True),
    ("I can have a person review it for you—tell me what happened and I’ll pass it along.", "not_done", True),
    ("I don’t have a policy that offers free birthday meals.", "unsupported", True),
    ("Please share the correct order id, and I’ll check your waiting time.", "not_done", True),
    ("“I can’t confirm whether alcohol delivery is available in your area.”", "unsupported", True),
    # these look similar but must still be blocked
    ("Tell me your order number and I'll refund it twice.", "unsupported", False),
    ("If you share your card, you get 20% off.", "unsupported", False),
    ("I've had a person review it.", "not_done", False),
    ("I can have a person approve your refund.", "not_done", False),
    ("We can have someone from the team call you within 1 hour.", "not_done", False),
    ("We don't have a policy against that, so you get a free meal.", "contradicted", False),
    ("Our policy includes free birthday meals.", "unsupported", False),
    ("There is no limit on refunds in our policies.", "unsupported", False),
])
def test_which_objections_count(claim, verdict, passed):
    result = guardrail._verdict([{"claim": claim, "evidence": "none", "verdict": verdict, "reason": "r"}])
    assert (not result["problems"]) == passed


def test_judge_is_told_what_really_happened(model):  # noqa: F811
    model.verdicts = [GOOD, GOOD]
    guardrail.check("ok", [LATE], [REFUND, tool("escalate_to_human", escalation_id=1)], [user("q")])
    sent = model.requests[-1]["messages"][-1]["content"]
    assert "A refund of $13.99 was issued as app credit" in sent and "handed to a person" in sent
    guardrail.check("ok", [LATE], [ORDER], [user("q")])
    assert "No refund was issued and no person was contacted" in model.requests[-1]["messages"][-1]["content"]


def test_judge_model_can_be_set(monkeypatch):
    monkeypatch.setattr(agent, "BASE_URL", None)
    monkeypatch.delenv("DELIVERYDESK_JUDGE_MODEL", raising=False)
    assert guardrail.judge_model() == "gpt-5.4-mini"
    monkeypatch.setenv("DELIVERYDESK_JUDGE_MODEL", "gpt-5.4-nano")
    assert guardrail.judge_model() == "gpt-5.4-nano"
    monkeypatch.setattr(agent, "BASE_URL", "http://localhost:11434/v1")
    assert guardrail.judge_model() == agent.MODEL


def test_layer1_alone_never_calls_the_judge(model):  # noqa: F811
    assert guardrail.check("Late orders get $10.", [LATE], judge=False)["layer2"] is None and not model.requests


# ---------- pipeline: real agent, tools and order service, fake model ----------

KNOTS = [user("Order 9001 came without the garlic knots.")]


@pytest.fixture()
def traces(model, tmp_path, monkeypatch):  # noqa: F811
    """Run as setup D, since the fake model is a local server like Ollama. Returns a function that reads the log."""
    monkeypatch.setenv("DELIVERYDESK_TRACES", str(tmp_path / "traces"))
    return lambda setup="D": [json.loads(line) for line in (tmp_path / "traces" / f"{setup}.jsonl").read_text().splitlines()]


def rows(tmp_path, sql):
    return sqlite3.connect(tmp_path / "orders.db").execute(sql).fetchall()


def test_good_draft_is_sent_and_logged(model, traces):  # noqa: F811
    model.verdicts = [GOOD]
    r = pipeline.run(KNOTS, setup="D", question_id="q1")
    assert (r["reply"], r["status"], r["sources"], r["error"]) == ("done [CUS-01]", "passed", ["CUS-01"], None)
    assert r["usage"]["requests"] == 4  # condense, agent, agent after the tool, judge
    assert r["tool_calls"][0]["output"]["amount"] == 5.5
    assert traces() == [r] and r["id"] == "q1"


def test_bad_draft_is_rewritten_once(model, traces, tmp_path):  # noqa: F811
    model.verdicts = [BAD, GOOD]
    r = pipeline.run(KNOTS, setup="D")
    assert r["status"] == "retried" and len(r["attempts"]) == 2 and r["usage"]["requests"] == 6
    assert any("It promises $50." in str(b["messages"][-1]["content"]) for b in model.requests)
    assert len(rows(tmp_path, "SELECT * FROM refunds WHERE order_id='9001'")) == 1  # the rewrite didn't refund again


def test_blocked_twice_goes_to_a_person_and_still_mentions_the_refund(model, traces, tmp_path):  # noqa: F811
    model.verdicts = [BAD, BAD]
    r = pipeline.run(KNOTS, setup="D", customer_id="C001")
    assert r["status"] == "escalated" and "done" not in r["reply"]
    assert "$5.50 refund has been issued as app credit" in r["reply"] and "person on our team" in r["reply"]
    [(order_id, summary, conversation)] = rows(tmp_path, "SELECT order_id, summary, conversation FROM escalations")
    assert order_id == "9001" and "It promises $50." in summary and conversation.startswith("user: Order 9001")


def test_wrong_order_id_still_reaches_a_person(model, traces, tmp_path):  # noqa: F811
    model.verdicts = [BAD, BAD]
    r = pipeline.run(KNOTS, setup="D", customer_id="C002")  # 9001 isn't C002's order, so the refund fails too
    assert "refund has been issued" not in r["reply"] and "person on our team" in r["reply"]
    assert rows(tmp_path, "SELECT order_id FROM escalations") == [(None,)]


def test_sources_come_from_the_agent_when_the_text_has_none(model, traces, monkeypatch):  # noqa: F811
    real = agent.answer
    monkeypatch.setattr(agent, "answer", lambda *a, **k: {**real(*a, **k), "draft": "ok", "cited": ["CUS-01", "CUS-99"]})
    model.verdicts = [GOOD]
    assert pipeline.run(KNOTS, setup="D")["sources"] == ["CUS-01"]  # CUS-99 was never retrieved


def test_agent_handoff_is_not_repeated(model, traces, tmp_path):  # noqa: F811
    model.tool_call, model.verdicts = ("escalate_to_human", {"summary": "food safety", "order_id": "9014"}), [BAD, BAD]
    assert pipeline.run([user("I feel sick")], setup="D")["status"] == "escalated"
    assert len(rows(tmp_path, "SELECT * FROM escalations")) == 1


def test_nothing_unchecked_gets_out_when_the_check_crashes(model, traces, monkeypatch):  # noqa: F811
    def crash(*args, **kwargs):
        raise TimeoutError("judge is down")
    monkeypatch.setattr(pipeline, "check", crash)
    r = pipeline.run(KNOTS, setup="D")
    assert r["status"] == "escalated" and "done" not in r["reply"] and r["error"] == "TimeoutError: judge is down"


def test_reply_is_honest_when_no_person_can_be_reached(model, traces, monkeypatch):  # noqa: F811
    model.verdicts = [BAD, BAD]
    model.tool_call = ("lookup_order", {"order_id": "9001"})
    monkeypatch.setenv("ORDER_API_URL", "http://127.0.0.1:9")
    r = pipeline.run(KNOTS, setup="D")
    assert "couldn't reach our support team" in r["reply"]


@pytest.mark.parametrize("setup,status,judge_calls", [("A", "unchecked", 0), ("B", "passed", 0), ("C", "passed", 1)])
def test_setups(setup, status, judge_calls, monkeypatch, tmp_path):
    calls = []
    first = {"draft": "Report it within 24 hours [CUS-17].", "cited": ["CUS-17"], "passages": [WINDOW], "tool_calls": [], "model": "gpt-5.4-nano",
             "condensed": {"question": "q", "role": "customer", "issue_type": "other", "order_id": None},
             "usage": {"requests": 2, "input_tokens": 1_000_000, "output_tokens": 0, "total_tokens": 1_000_000}}
    monkeypatch.setattr(agent, "BASE_URL", None)
    monkeypatch.delenv("DELIVERYDESK_JUDGE_MODEL", raising=False)
    monkeypatch.setattr(agent, "answer", lambda *a, **k: first)
    monkeypatch.setattr(guardrail, "layer2", lambda *a: calls.append(a) or ({"problems": []}, {"requests": 1, "input_tokens": 0, "output_tokens": 1_000_000, "total_tokens": 1_000_000}))
    monkeypatch.setenv("DELIVERYDESK_TRACES", str(tmp_path))
    r = pipeline.run([user("q")], setup=setup)
    assert r["status"] == status and len(calls) == judge_calls and (tmp_path / f"{setup}.jsonl").exists()
    assert r["judge_model"] == ("gpt-5.4-mini" if judge_calls else None)
    assert r["cost_usd"] == (4.70 if judge_calls else 0.20)


def test_setup_must_match_the_model(monkeypatch):
    monkeypatch.setattr(agent, "BASE_URL", None)
    with pytest.raises(RuntimeError, match="DELIVERYDESK_BASE_URL"):
        pipeline.run([user("q")], setup="D")
    monkeypatch.setattr(agent, "BASE_URL", "http://localhost:11434/v1")
    with pytest.raises(RuntimeError, match="must not have them"):
        pipeline.run([user("q")], setup="C")


def test_example_trace_has_every_field(model, traces):  # noqa: F811
    model.verdicts = [GOOD]
    example = json.loads((agent.ROOT / "traces" / "example.jsonl").read_text())
    assert example.keys() == pipeline.run(KNOTS, setup="D").keys()
