"""The website with a stand-in for the pipeline: no key and no API calls."""
import copy
import json
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest
from streamlit.util import calc_hash

from app import live, ticket
from src import pipeline

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = json.loads((ROOT / "traces" / "example.jsonl").read_text(encoding="utf-8"))
TEXT = json.loads((ROOT / "app" / "content.json").read_text(encoding="utf-8"))
CHAT, TITLES = TEXT["chat"], {"CUS-08": "Compensation for a late order"}


def open_page(name, **signed_in):
    at = AppTest.from_file(str(ROOT / "app" / "streamlit_app.py"), default_timeout=60)
    for key, value in signed_in.items():
        at.session_state[key] = value
    at._page_hash = calc_hash(name)  # switch_page only knows pages that are files
    at.run()
    assert not at.exception
    return at


def everything(at):
    return " ".join([str(e.value) for e in [*at.markdown, *at.caption, *at.error, *at.info]] + [e.proto.body for part in (at, at.sidebar) for e in part.get("html")])


def press(at, label):
    next(b for b in at.button if b.label == label).click().run()
    assert not at.exception
    return at


@pytest.fixture()
def key(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "not-a-real-key")
    monkeypatch.delenv("DELIVERYDESK_BASE_URL", raising=False)


@pytest.fixture()
def calls(key, monkeypatch):
    found = []

    def run(history, role=None, customer_id=None, setup="C", question_id=None):
        found.append({"text": history[-1]["content"], "turns": len(history), "role": role, "customer_id": customer_id, "setup": setup})
        return {**EXAMPLE, "setup": setup}
    monkeypatch.setattr(pipeline, "run", run)
    return found


def chat_as(side, name):
    at = open_page(side if side == "deliver" else "order")
    at.text_input[0].set_value(name)
    press(at, TEXT["sign_in"]["buttons"]["courier" if side == "deliver" else "customer"])
    at._page_hash = calc_hash("ask")
    return at.run()


# ---------- support ----------

def test_you_type_your_own_name_and_start_fresh(calls):
    at = chat_as("order", "Aash")
    assert "Aash" in everything(at) and "ordered anything yet" in everything(at)
    assert not at.selectbox  # no list of made-up customers to pick from
    press(at, "What do I get if my order is more than an hour late?")
    assert calls[0]["role"] == "customer" and calls[0]["customer_id"].startswith("C2") and calls[0]["setup"] == "C"
    assert "\\$13.99" in at.chat_message[1].markdown[0].value and "[CUS-08]" not in at.chat_message[1].markdown[0].value
    assert CHAT["thinking"]["stops"]["held"] in everything(at)


def test_an_empty_name_is_refused():
    at = press(open_page("order"), TEXT["sign_in"]["buttons"]["customer"])
    assert TEXT["sign_in"]["empty"] in everything(at) and "customer" not in at.session_state


def test_follow_up_questions_send_the_whole_chat(calls):
    at = chat_as("order", "Follow Up")
    at.chat_input[0].set_value("Where is my order?").run()
    at.chat_input[0].set_value("And the refund?").run()
    assert [c["turns"] for c in calls] == [1, 3] and not at.exception
    press(at, CHAT["details_button"])
    assert at.session_state.shown == 1


def test_couriers_are_not_signed_in_as_a_customer(calls):
    at = chat_as("deliver", "Rider")
    at.radio(key="setup").set_value("A").run()
    at.chat_input[0].set_value("When do I get paid?").run()
    assert calls[-1]["role"] == "courier" and calls[-1]["customer_id"] is None and calls[-1]["setup"] == "A"


def test_a_failed_call_can_be_sent_again(calls, monkeypatch):
    at = chat_as("order", "No Wifi")
    monkeypatch.setattr(pipeline, "run", lambda *a, **k: 1 / 0)
    at.chat_input[0].set_value("hello").run()
    assert "Check your connection" in everything(at) and "ZeroDivisionError" not in everything(at)
    at.run()
    assert not at.chat_message


def test_without_a_key_it_says_how_to_start(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("DELIVERYDESK_BASE_URL", raising=False)
    assert "--env-file .env" in everything(chat_as("order", "No Key"))


def test_ordering_and_following_it():
    at = open_page("order")
    at.text_input[0].set_value("Hungry <b>")
    press(at, TEXT["sign_in"]["buttons"]["customer"])
    next(b for b in at.button if b.key == "addGarlic Knots").click().run()
    press(at, TEXT["order"]["place"])
    assert "Tony&#x27;s Pizzeria" in everything(at) and TEXT["order"]["updates"] in everything(at) and "Hungry &lt;b&gt;" in everything(at)


def test_only_this_computer_can_open_it():
    assert 'address = "127.0.0.1"' in (ROOT / ".streamlit" / "config.toml").read_text()


# ---------- the other pages: free, and no key needed ----------

def test_the_free_pages_open_without_a_key(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert "Who built it" in everything(open_page(""))
    assert "made-up claim" in everything(open_page("results"))


def test_a_case_can_be_solved_and_put_back():
    at = open_page("inbox")
    assert "allergic" in everything(at).lower()  # the safety report is opened first
    press(at, TEXT["inbox"]["solve"])
    at.session_state["view"] = "solved"
    press(at.run(), TEXT["inbox"]["reopen"])
    assert TEXT["inbox"]["nothing_solved"] in everything(at)


def test_help_centre_search():
    at = open_page("help")
    at.text_input[0].set_value("late order").run()
    assert "Compensation for a late order" in [b.label for b in at.button][:3]
    at.text_input[0].set_value("xylophone").run()
    assert TEXT["help"]["nothing"] in everything(at)


# ---------- how it got there ----------

def test_the_steps_arrive_while_the_pipeline_runs(monkeypatch):
    first, second = EXAMPLE["attempts"]
    verdicts = [first["check"], second["check"]]
    monkeypatch.setattr(pipeline, "run", lambda history, **options: [pipeline.check(a["draft"]) for a in EXAMPLE["attempts"]] and EXAMPLE)
    monkeypatch.setattr(pipeline, "check", lambda draft: verdicts.pop(0))
    live._wrap(pipeline, "check", before=lambda draft: live._tell("checking"), after=lambda args, v: live._tell("checked", draft=args[0], check=v))
    seen = [(known.get("now"), len(known["attempts"])) for known in live.run([{"role": "user", "content": "hi"}])]
    assert seen == [("reading", 0), ("checking", 0), ("checked", 1), ("checking", 1), ("checked", 2), (None, 2)]


def test_held_back_words_are_marked():
    html = ticket.draw(EXAMPLE, CHAT, TITLES)
    assert html.count('class="slip"') == 1 and "<mark>Order 9009 was 75 minutes late" in html
    assert "No tool result shows that the credit was issued." in html and "[CUS-08]" not in html and TITLES["CUS-08"] in html


def test_text_from_the_model_never_runs():
    record = copy.deepcopy(EXAMPLE)
    record["condensed"]["question"] = "<script>alert(1)</script>"
    for a in record["attempts"]:
        a["draft"] = "<script>alert(1)</script>"
        for c in a["check"]["layer2"]["claims"]:
            c["claim"] = c["reason"] = "<img src=x onerror=alert(1)>"
        a["check"]["layer2"]["problems"] = ["<u>odd</u>"] if not a["check"]["passed"] else []
    html = ticket.draw(record, CHAT, TITLES)
    assert "<script" not in html and "<img" not in html and "<u>" not in html


def test_every_setup_can_be_drawn():
    first = EXAMPLE["attempts"][1]
    off = {**EXAMPLE, "status": "unchecked", "attempts": [{"draft": first["draft"], "check": None}]}
    assert CHAT["thinking"]["stops"]["unchecked"] in ticket.draw(off, CHAT, TITLES)
    one = {**EXAMPLE, "status": "passed", "attempts": [{"draft": first["draft"], "check": {**first["check"], "layer2": None}}]}
    assert "84% match" in ticket.draw(one, CHAT, TITLES)
    twice = {**EXAMPLE, "status": "escalated", "attempts": [EXAMPLE["attempts"][0]] * 2, "cost_usd": None}
    assert ticket.draw(twice, CHAT, TITLES).count('class="slip"') == 2 and "team inbox" in ticket.draw(twice, CHAT, TITLES)
    assert CHAT["errors"]["check_failed"].split("'")[0] in ticket.draw({**EXAMPLE, "status": "escalated", "attempts": [], "error": "timeout"}, CHAT, TITLES)


def test_every_saved_answer_can_be_drawn():
    for path in (ROOT / "eval" / "results" / "test").glob("[ABC].jsonl"):
        for text in path.read_text(encoding="utf-8").splitlines():
            assert "stop" in ticket.draw(json.loads(text), CHAT, TITLES)
