"""Runs the real agent code, MCP server and order service against a fake model server, so no key is needed.

These check the plumbing. What the model decides is checked by scripts/run_agent_cases.py.
"""
import json
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from src import agent
from tests.test_order_api import client, live_server  # noqa: F401  (pytest fixtures)

PASSAGE = {"article_id": "CUS-01", "text": "Missing items are refunded as app credit.", "score": 0.9}
KNOTS = {"order_id": "#9001", "issue_type": "missing_items", "item_names": ["garlic knots"]}


class FakeModel(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        self.server.requests.append(body)
        prompt, last = str(body["messages"][0]["content"]), body["messages"][-1]
        message = {"role": "assistant", "content": json.dumps({"answer": "done [CUS-01]", "cited_passage_ids": ["CUS-01"]})}
        if prompt.startswith("Summarize"):
            message["content"] = "customer, order 9001"
        elif prompt.startswith("Rewrite the user"):
            message["content"] = json.dumps({"question": "q", "role": "customer", "issue_type": "missing_items", "order_id": "9001"})
        elif prompt.startswith("You check replies"):  # the guardrail's judge: give out server.verdicts in order
            message["content"] = json.dumps(self.server.verdicts.pop(0))
        elif body.get("tools") and last["role"] != "tool":
            name, args = self.server.tool_call
            message = {"role": "assistant", "content": None, "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}
        reply = json.dumps({
            "id": "x", "object": "chat.completion", "created": 1, "model": "fake",
            "choices": [{"index": 0, "finish_reason": "stop", "message": message}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        }).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(reply)))
        self.end_headers()
        self.wfile.write(reply)


@pytest.fixture()
def model(live_server, monkeypatch):  # noqa: F811
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeModel)
    server.requests, server.audiences, server.verdicts, server.tool_call = [], [], [], ("issue_refund", KNOTS)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(agent, "BASE_URL", f"http://127.0.0.1:{server.server_port}/v1")
    monkeypatch.setattr(agent, "retrieve", lambda q, k, audience: server.audiences.append(audience) or [PASSAGE])
    monkeypatch.setenv("ORDER_API_URL", live_server)  # not port 8000, so this also proves the setting reaches the tools
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    yield server
    server.shutdown()


def user(text):
    return {"role": "user", "content": text}


def output(result):
    """The first tool call's result as text (the SDK wraps it, so don't depend on the exact shape)."""
    return str(result["tool_calls"][0]["output"])


def test_answer_uses_the_tools(model):
    result = agent.answer([user("Order #9001 came without the garlic knots.")])
    assert result["draft"] == "done [CUS-01]" and result["cited"] == ["CUS-01"] and result["passages"] == [PASSAGE]
    assert "refund_id" in output(result) and "5.5" in output(result)
    assert result["usage"]["requests"] == 3


def test_several_chats_at_once(model):
    model.tool_call = ("lookup_order", {"order_id": "9001"})
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda _: agent.answer([user("Where is order 9001?")]), range(4)))
    assert all("Pepperoni Pizza" in output(r) for r in results)


def test_role_and_customer_come_from_the_app(model):
    result = agent.answer([user("Refund order 9001")], customer_id="C002")  # 9001 belongs to C001
    assert "not found on this customer" in output(result)
    assert agent.answer([user("hi")], role="courier")["condensed"]["role"] == "courier"
    assert model.audiences == ["customer", "courier"]


def test_escalation_saves_the_whole_conversation(model, tmp_path):
    model.tool_call = ("escalate_to_human", {"summary": "food safety", "order_id": "9014"})
    agent.answer([user("I feel sick"), {"role": "assistant", "content": "Which order?"}, user("9014")])
    row = sqlite3.connect(tmp_path / "orders.db").execute("SELECT conversation FROM escalations").fetchone()
    assert row[0] == "user: I feel sick\nassistant: Which order?\nuser: 9014"


@pytest.mark.parametrize("customer,saved", [("C001", "9001"), ("C002", None)])  # 9001 isn't C002's order
def test_escalation_without_an_order_id_uses_the_one_from_the_chat(model, tmp_path, customer, saved):
    model.tool_call = ("escalate_to_human", {"summary": "food safety"})
    agent.answer([user("I got sick after eating order 9001")], customer_id=customer)
    assert sqlite3.connect(tmp_path / "orders.db").execute("SELECT order_id FROM escalations").fetchall() == [(saved,)]


def test_the_word_none_is_not_an_order_id(model, monkeypatch):
    monkeypatch.setattr(agent.Condensed, "model_dump", lambda self: {"question": "q", "role": "customer", "issue_type": "x", "order_id": "None"})
    assert agent.answer([user("wrong item")])["condensed"]["order_id"] is None
    assert any("Order id: not given" in str(b["messages"][-1]["content"]) for b in model.requests)


def test_long_chat_is_summarized_without_an_openai_key(model):
    history = [user(f"m{i}") if i % 2 == 0 else {"role": "assistant", "content": f"m{i}"} for i in range(9)]
    assert agent.answer(history)["usage"]["requests"] == 4  # one extra call for the summary
    assert "m0" in str(model.requests[0]) and "m0" not in str(model.requests[-1])


def test_rewrite_gets_the_problems_but_no_tools(model):
    history = [user("Order 9001 came without the garlic knots.")]
    first = agent.answer(history)
    fixed = agent.rewrite(history, first, ["It promised a $50 credit."])
    sent = model.requests[-1]
    assert not sent.get("tools") and "It promised a $50 credit." in sent["messages"][-1]["content"]
    assert "refund_id" in sent["messages"][-1]["content"]  # it can see the refund that was already issued
    assert fixed["tool_calls"] == first["tool_calls"] and fixed["usage"]["requests"] == first["usage"]["requests"] + 1
