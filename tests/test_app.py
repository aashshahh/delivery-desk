"""The website with a stand-in for the pipeline: no key and no API calls."""
import json
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from src import pipeline

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = json.loads((ROOT / "traces" / "example.jsonl").read_text(encoding="utf-8"))


@pytest.fixture()
def app(monkeypatch):
    calls = []

    def run(history, role=None, customer_id=None, setup="C", question_id=None):
        calls.append({"text": history[-1]["content"], "turns": len(history), "role": role, "customer_id": customer_id, "setup": setup})
        return {**EXAMPLE, "setup": setup}
    monkeypatch.setattr(pipeline, "run", run)
    monkeypatch.setenv("OPENAI_API_KEY", "not-a-real-key")
    monkeypatch.delenv("ORDER_API_URL", raising=False)
    at = AppTest.from_file(str(ROOT / "app" / "streamlit_app.py"), default_timeout=60).run()
    assert not at.exception
    return at, calls


def everything(at):
    return " ".join(str(e.value) for e in [*at.markdown, *at.caption, *at.error])


def test_a_demo_button_signs_in_and_asks(app):
    at, calls = app
    next(b for b in at.button if "\\$25 credit" in b.label).click().run()
    assert not at.exception
    assert calls == [{"text": calls[0]["text"], "turns": 1, "role": "customer", "customer_id": "C008", "setup": "C"}]
    shown = everything(at)
    assert "\\$13.99" in shown and "[CUS-08]" not in at.chat_message[1].markdown[0].value
    assert "Held back" in shown  # the blocked first draft is in the details


def test_follow_up_questions_send_the_whole_chat(app):
    at, calls = app
    at.chat_input[0].set_value("Where is my order?").run()
    at.chat_input[0].set_value("And the refund?").run()
    assert [c["turns"] for c in calls] == [1, 3] and not at.exception


def test_couriers_are_not_signed_in_as_a_customer(app):
    at, calls = app
    at.radio(key="role").set_value("courier").run()
    at.radio(key="setup").set_value("A").run()
    at.chat_input[0].set_value("When do I get paid?").run()
    assert calls[-1]["role"] == "courier" and calls[-1]["customer_id"] is None and calls[-1]["setup"] == "A"


def test_a_failed_call_can_be_sent_again(app, monkeypatch):
    at, _ = app
    monkeypatch.setattr(pipeline, "run", lambda *a, **k: 1 / 0)
    at.chat_input[0].set_value("hello").run()
    assert "Check your connection" in everything(at) and "ZeroDivisionError" not in everything(at)
    assert at.session_state.messages == []


def test_without_a_key_it_says_how_to_start(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("DELIVERYDESK_BASE_URL", raising=False)
    at = AppTest.from_file(str(ROOT / "app" / "streamlit_app.py"), default_timeout=60).run()
    assert "--env-file .env" in everything(at)


def test_only_this_computer_can_open_it():
    assert 'address = "127.0.0.1"' in (ROOT / ".streamlit" / "config.toml").read_text()
