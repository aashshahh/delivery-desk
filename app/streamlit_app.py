"""The website: chat with the assistant and see what the guardrail did. All the words are in app/content.json.

uv run --env-file .env streamlit run app/streamlit_app.py

It starts its own order service on a throwaway database, so data/orders.db never changes. "Start over" puts every order back,
so a refund you rehearsed works again in the demo. Each question costs about a cent or less in API calls.
"""
import atexit
import json
import os
import re
import shutil
import socket
import sqlite3
import sys
import tempfile
import traceback
from pathlib import Path

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from eval.run_eval import start_worker  # noqa: E402
from src import pipeline  # noqa: E402
from src.ingest import ARTICLES, load_article  # noqa: E402

TEXT = json.loads((ROOT / "app" / "content.json").read_text(encoding="utf-8"))
CHAT = TEXT["chat"]
RESULTS = ROOT / "eval" / "results" / "test"
BADGES = {"unchecked": ("gray", ":material/remove:"), "passed": ("green", ":material/check:"),
          "retried": ("orange", ":material/edit:"), "escalated": ("blue", ":material/person:")}


@st.cache_resource(show_spinner=False)
def order_service():
    """Start the order service once for the whole app and return the folder with its database."""
    folder = Path(tempfile.mkdtemp()) / "orders"
    with socket.socket() as s:  # ask for any free port
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = start_worker(folder, port)
    atexit.register(server.terminate)
    os.environ["ORDER_API_URL"] = f"http://127.0.0.1:{port}"
    os.environ["DELIVERYDESK_TRACES"] = str(ROOT / "traces" / "app")  # apart from the evaluation traces
    return folder


@st.cache_data
def accounts(db):
    """The customers behind the hand-built orders, with all their orders."""
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    rows = conn.execute("SELECT * FROM orders WHERE customer_id IN (SELECT customer_id FROM orders WHERE order_id >= '9001') "
                        "ORDER BY customer_id, order_id DESC").fetchall()
    conn.close()
    found = {}
    for r in rows:
        found.setdefault(r["customer_id"], {"name": r["customer_name"], "orders": []})["orders"].append(
            {"id": r["order_id"], "restaurant": r["restaurant"], "status": r["status"].replace("_", " "),
             "items": ", ".join(f"{i['quantity']} {i['name']}" for i in json.loads(r["items"]))})
    return found


def md(text):
    """Streamlit reads $...$ as a formula, which would garble every reply with two prices in it."""
    return text.replace("$", "\\$")


def without_ids(text):
    """The sources are listed under the reply, so the [CUS-01] marks inside it are noise."""
    return re.sub(r"\s*\[(?:CUS|COU)-\d\d(?:[,;]\s*(?:CUS|COU)-\d\d)*\]", "", text)


def start_over():
    folder = order_service()
    shutil.copyfile(folder / "clean.db", folder / "orders.db")
    st.session_state.messages = []


def use_demo(question):
    start_over()
    st.session_state.role = question["role"]
    if question["customer_id"]:
        st.session_state.account = question["customer_id"]
    st.session_state.pending = question["text"]


# ---------- chat ----------

def show_check(record):
    words = CHAT["details"]
    with st.expander(CHAT["details_button"]):
        for attempt in record["attempts"]:
            if attempt["check"] and not attempt["check"]["passed"]:
                st.markdown(f"**{words['held_back']}**")
                st.markdown("> " + md(attempt["draft"]).replace("\n", "\n> "))
                st.markdown(f"**{words['reasons']}**")
                st.markdown("\n".join(f"- {md(p)}" for p in attempt["check"]["problems"]))
        if record["tool_calls"]:
            st.markdown(f"**{words['tools']}**")
            for call in record["tool_calls"]:
                out = call["output"]
                result = out.get("reason") or out.get("error") or out.get("status") or ""
                amount = f" (${out['amount']:.2f})" if out.get("amount") else ""
                st.markdown(md(f"- {CHAT['tools'].get(call['name'], call['name'])}: {result}{amount}"))
        last = record["attempts"][-1]["check"] if record["attempts"] else None
        if last and last["layer1"]["scores"]:
            st.markdown(f"**{words['similarity']}**")
            st.dataframe(pd.DataFrame(last["layer1"]["scores"]), hide_index=True, column_config={
                "sentence": st.column_config.TextColumn("Sentence", width="large"),
                "score": st.column_config.ProgressColumn("Score", min_value=0, max_value=1, format="%.2f")})
        cost = "" if record["cost_usd"] is None else f", {words['cost'].lower()} ${record['cost_usd']:.4f}"
        st.caption(md(f"{words['time']} {record['latency_s']:.1f}s{cost}"))


def show_reply(record):
    st.markdown(md(without_ids(record["reply"])))
    badge = CHAT["badges"][record["status"]]
    color, icon = BADGES[record["status"]]
    st.badge(badge["label"], color=color, icon=icon)
    agent_handed_off = any("escalation_id" in c["output"] for c in record["tool_calls"])
    if record["error"]:
        st.caption(CHAT["errors"]["check_failed"])
    elif agent_handed_off and record["status"] != "escalated":
        st.caption(CHAT["agent_handoff"])
    else:
        st.caption(badge["text"])
    for article_id in record["sources"]:
        meta, body = load_article(ARTICLES / f"{article_id}.md")
        with st.popover(f"{CHAT['sources_label']}: {meta['title']}", icon=":material/article:"):
            st.markdown(md(body.split("\n", 1)[1].replace("\n## ", "\n#### ")))
    show_check(record)


def ask(text, customer_id, setup):
    st.session_state.messages.append({"role": "user", "content": text})
    with st.chat_message("user"):
        st.markdown(md(text))
    with st.chat_message("assistant"):
        history = [{"role": m["role"], "content": m["content"]} for m in st.session_state.messages]
        try:
            with st.spinner(CHAT["working"]):
                record = pipeline.run(history, role=st.session_state.role, customer_id=customer_id, setup=setup)
        except Exception:
            traceback.print_exc()  # in the terminal
            st.session_state.messages.pop()  # so the question can be sent again
            st.error(CHAT["errors"]["no_connection"])
            return
        show_reply(record)
    st.session_state.messages.append({"role": "assistant", "content": record["reply"], "record": record})


def chat_page():
    try:
        customers = accounts(str(order_service() / "clean.db"))
    except RuntimeError:
        st.error(CHAT["errors"]["order_service_down"])
        st.stop()
    st.session_state.setdefault("messages", [])
    st.session_state.setdefault("role", "customer")
    st.session_state.setdefault("account", "C001")
    st.session_state.setdefault("setup", "C")

    with st.sidebar:
        st.radio(CHAT["role_label"], list(CHAT["roles"]), key="role", format_func=CHAT["roles"].get, horizontal=True, on_change=start_over)
        customer_id = None
        if st.session_state.role == "customer":
            customer_id = st.selectbox(CHAT["account_label"], list(customers), key="account",
                                       format_func=lambda c: customers[c]["name"], on_change=start_over)
            st.markdown(f"**{CHAT['orders_label']}**")
            for o in customers[customer_id]["orders"]:
                st.caption(f"**{o['id']}** {o['restaurant']}, {o['status']}  \n{o['items']}")
        setup = st.radio(CHAT["setup_label"], list(CHAT["setups"]), key="setup", format_func=lambda s: CHAT["setups"][s]["name"],
                         captions=[s["text"] for s in CHAT["setups"].values()])
        st.button(CHAT["reset_button"], on_click=start_over, width="stretch")

    if not os.environ.get("OPENAI_API_KEY") and not os.environ.get("DELIVERYDESK_BASE_URL"):
        st.error(CHAT["errors"]["no_key"])
        st.stop()

    typed = st.chat_input(CHAT["input_placeholder"])
    text = st.session_state.pop("pending", None) or (typed or "").strip()
    if st.session_state.messages or text:
        st.subheader(TEXT["site"]["name"])
    else:
        st.title(TEXT["hero"]["heading"])
        st.markdown(CHAT["intro"])
        st.caption(CHAT["empty_state"])
        for question in TEXT["demo_questions"]:
            st.button(md(question["text"]), key=question["label"], on_click=use_demo, args=(question,))
    for m in st.session_state.messages:
        with st.chat_message(m["role"]):
            if "record" in m:
                show_reply(m["record"])
            else:
                st.markdown(md(m["content"]))
    if text:
        ask(text, customer_id, setup)


# ---------- other pages ----------

def how_page():
    problem, how, example, limits = (TEXT[k] for k in ("problem", "how_it_works", "example", "limits"))
    st.title(how["heading"])
    for n, step in enumerate(how["steps"], 1):
        st.markdown(f"**{n}. {step['title']}**  \n{step['text']}")
    st.header(problem["heading"])
    st.markdown(md(problem["text"]))
    st.header(example["heading"])
    st.markdown(f"*{example['question']}*")
    left, right = st.columns(2)
    with left.container(border=True):
        st.badge(example["blocked_label"], color="red", icon=":material/block:")
        st.markdown(md(example["blocked_draft"]))
        st.caption(example["blocked_reason"])
    with right.container(border=True):
        st.badge(example["sent_label"], color="green", icon=":material/check:")
        st.markdown(md(example["sent_reply"]))
    st.caption(example["caption"])
    st.header(limits["heading"])
    st.markdown("\n".join(f"- {md(item)}" for item in limits["items"]))


def results_table(summary, metrics):
    """One row per measure, one column per setup, straight from summary.csv."""
    def cell(row, column):
        value = row.get(column)
        if pd.isna(value):
            return "n/a"
        if f"{column}_low" in row:
            return f"{value:.0%} ({row[column + '_low']:.0%} to {row[column + '_high']:.0%})"
        return f"{value:.1f}s"
    names = {s: CHAT["setups"][s]["name"] for s in summary["setup"] if s in CHAT["setups"]}
    return pd.DataFrame({name: [cell(summary[summary["setup"] == s].iloc[0], m["column"]) for m in metrics] for s, name in names.items()},
                        index=[f"{m['label']} ({m['good']} is better)" for m in metrics])


def results_page():
    words = TEXT["results"]
    st.title(words["heading"])
    if not (RESULTS / "summary.csv").exists():
        st.info(words["empty_state"])
        return
    summary = pd.read_csv(RESULTS / "summary.csv")
    st.markdown(words["text"].replace("{answers}", str(int(summary["answers"].min()))))
    st.table(results_table(summary, words["metrics"]))
    st.caption(words["caption"] + (" " + words["labelled"] if (ROOT / "eval" / "human_labels.csv").exists() else ""))
    for chart, alt in (("hallucination_by_setup.png", words["metrics"][0]["label"]), ("guardrail_tradeoff.png", words["metrics"][2]["label"])):
        if (RESULTS / chart).exists():
            st.image(str(RESULTS / chart), caption=alt)


def team_page():
    st.title(TEXT["team"]["heading"])
    st.markdown(TEXT["team"]["text"])
    for member in TEXT["team"]["members"]:
        st.markdown(f"**{member['name']}**  \n{member['part']}")


st.set_page_config(page_title=TEXT["site"]["page_title"], page_icon=":material/support_agent:", layout="centered")
nav = TEXT["site"]["nav"]
page = st.navigation([st.Page(chat_page, title=nav[0], default=True), st.Page(how_page, title=nav[1], url_path="how"),
                      st.Page(results_page, title=nav[2], url_path="results"), st.Page(team_page, title=nav[3], url_path="team")], position="top")
page.run()
st.divider()
st.caption(TEXT["footer"])
