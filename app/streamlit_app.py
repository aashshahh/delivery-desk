"""The website: order food under your own name, deliver it, get help from the assistant, and answer the cases it hands to a person.
All the words are in app/content.json.

uv run --env-file .env streamlit run app/streamlit_app.py

To show both sides, open the site in two windows: sign in on Order in one and on Deliver in the other. Every window updates by itself.
It starts its own order service on a throwaway database, so data/orders.db never changes and a restart gives you an empty demo.
Each question to the assistant costs about a cent or less in API calls. Everything else is free.
app/world.py moves the orders, app/live.py reports each step of the assistant, app/ticket.py draws those steps and app/style.css has the look.
"""
import atexit
import base64
import csv
import json
import os
import re
import socket
import sys
import tempfile
import traceback
from html import escape
from pathlib import Path

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app import live, ticket, world  # noqa: E402
from eval.run_eval import load_jsonl, start_worker  # noqa: E402
from scripts.make_orders import MENU  # noqa: E402
from src.ingest import ARTICLES, load_article  # noqa: E402

TEXT = json.loads((ROOT / "app" / "content.json").read_text(encoding="utf-8"))
CHAT, STATIC = TEXT["chat"], ROOT / "app" / "static"
RESULTS = ROOT / "eval" / "results" / "test"
SAFETY = re.compile(r"allerg|\bsick\b|\bill(?:ness)?\b|glass|plastic|foreign|\bhair\b|injur|accident|crash|unsafe", re.I)


@st.cache_resource(show_spinner=False)
def demo():
    """Start the order service once for the whole app, on its own database, and set the live orders moving."""
    folder = Path(tempfile.mkdtemp()) / "orders"
    with socket.socket() as s:  # ask for any free port
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = start_worker(folder, port)
    atexit.register(server.terminate)
    os.environ["ORDER_API_URL"] = f"http://127.0.0.1:{port}"
    os.environ["DELIVERYDESK_TRACES"] = str(ROOT / "traces" / "app")  # apart from the evaluation traces
    return world.World(folder / "orders.db").start()


@st.cache_data
def articles():
    """Every help article: {id: {title, audience, category, policy, text}}"""
    with open(ROOT / "data" / "catalogue.csv", newline="", encoding="utf-8") as f:
        return {r["article_id"]: {**r, "text": load_article(ARTICLES / f"{r['article_id']}.md")[1].split("\n", 1)[1].strip()} for r in csv.DictReader(f)}


def titles():
    return {i: a["title"] for i, a in articles().items()}


def md(text):
    """Streamlit reads $...$ as a formula, which would garble every reply with two prices in it."""
    return text.replace("$", "\\$")


def picture(name, cls=""):
    data = base64.b64encode((STATIC / name).read_bytes()).decode()
    return f'<img class="{cls}" alt="" src="data:image/svg+xml;base64,{data}">'


def heading(text, lead=""):
    """The outlined pink headline from the slides."""
    st.html(f'<h1 class="big">{escape(text)}</h1>' + (f'<p class="lead">{escape(lead)}</p>' if lead else ""))


def items_of(order):
    return ", ".join(f"{i['quantity']} {i['name']}" for i in json.loads(order["items"]))


def money(amount):
    return f"${amount:.2f}"


# ---------- people ----------

def sign_in(side, name):
    if name.strip():
        st.session_state[side] = demo().sign_in(side, name)
        st.session_state.side = side


def sign_out(side):
    person = st.session_state.pop(side)
    if side == "courier":
        demo().leave(person)
    for key in ("about", "shown", "cart"):
        st.session_state.pop(key, None)


def name_form(sides):
    """Type your own name. There is no list to pick from."""
    words = TEXT["sign_in"]
    with st.form("name", border=False, width=440):
        name = st.text_input(words["label"], placeholder=words["placeholder"], max_chars=40, autocomplete="off")
        with st.container(horizontal=True):
            pressed = [side for side in sides if st.form_submit_button(words["buttons"][side], type="primary" if side == sides[0] else "secondary")]
        st.html(f'<p class="quiet">{escape(words["note"])}</p>')
    if pressed:
        if not name.strip():
            st.error(words["empty"])
            return
        sign_in(pressed[0], name)
        st.rerun()


def hello(person, side):
    with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="bottom"):
        st.html(f'<h1 class="big">{escape(TEXT["sign_in"]["hello"].replace("{name}", person["name"]))}</h1>', width="content")
        st.button(TEXT["sign_in"]["out"], on_click=sign_out, args=(side,), type="tertiary")


@st.fragment(run_every=2)
def notices(page):
    """Pop up what just happened to your order, on whichever page you are. The Order and Deliver pages already show it themselves."""
    for side, own_page in (("customer", "order"), ("courier", "deliver")):
        person = st.session_state.get(side)
        if not person:
            continue
        seen = st.session_state.setdefault("seen", {})
        new = demo().updates(person["id"], after=seen.get(person["id"], 0))
        if new:
            if page != own_page and person["id"] in seen:
                for u in new[-3:]:
                    st.toast(md(u["text"]), icon=":material/notifications:", duration=6)
            seen[person["id"]] = new[-1]["id"]
        seen.setdefault(person["id"], 0)


# ---------- the map and the order card ----------

ROAD = [(84, 214), (230, 214), (230, 100), (452, 100), (452, 206), (632, 206)]  # the pink line in app/static/map.svg, which is 720 by 300


def place_on_road(part):
    """Where the scooter is after this part (0 to 1) of the ride, in percent of the map."""
    legs = [(a, b, abs(a[0] - b[0]) + abs(a[1] - b[1])) for a, b in zip(ROAD, ROAD[1:])]
    left = max(0, min(1, part)) * sum(length for *_, length in legs)
    for (x1, y1), (x2, y2), length in legs:
        if left <= length:
            return (x1 + (x2 - x1) * left / length) / 7.2, (y1 + (y2 - y1) * left / length) / 3
        left -= length
    return ROAD[-1][0] / 7.2, ROAD[-1][1] / 3


def map_of(order):
    """The scooter glides from where it was a second ago to where it is now."""
    part = {"riding": max(0.07, order["done"] / world.TAKES["riding"]), "at_door": 1}.get(order["stage"], 0.07)  # 0.07: parked next to the restaurant, not on it
    if order["stage"] == "done" and order["status"] in ("delivered", "late"):
        part = 1
    before = st.session_state.setdefault("ride", {}).get(order["order_id"], part)
    st.session_state.ride[order["order_id"]] = part
    (x0, y0), (x1, y1) = place_on_road(before), place_on_road(part)
    return f'<div class="map"><div class="rider" style="--x0:{x0:.1f}%;--y0:{y0:.1f}%;--x1:{x1:.1f}%;--y1:{y1:.1f}%">{picture("scooter.svg")}</div></div>'


def headline(order):
    words = TEXT["order"]["headline"]
    key = order["stage"] if order["stage"] != "done" else order["status"]
    if key == "riding" and order["delayed"]:
        key = "delayed"
    return words[key].replace("{restaurant}", order["restaurant"]).replace("{courier}", order["courier_name"])


def arriving(order):
    words = TEXT["order"]
    if order["stage"] == "done":
        return words["arrived"].replace("{time}", world.clock(order["delivered_at"])) if order["delivered_at"] else ""
    return words["arriving"].replace("{time}", world.clock(world.arrival(order))).replace("{minutes}", str(max(1, round(world.minutes_left(order)))))


def timeline(person_id, order_id):
    found = demo().updates(person_id, order_id=order_id)
    fresh = st.session_state.get("last_update") != (order_id, found[-1]["id"]) if found else False
    if found:
        st.session_state.last_update = (order_id, found[-1]["id"])
    return '<ol class="route">' + "".join(
        f'<li class="stop{" new" if fresh and u is found[-1] else ""}{" last" if u is found[-1] else ""}"><h3>{escape(u["text"])}</h3><p class="quiet">{world.clock(u["at"])}</p></li>' for u in found) + "</ol>"


def order_line(order):
    refunded = f'<em>{escape(CHAT["refunded"].replace("{amount}", money(order["refunded"])))}</em>' if order["refunded"] else ""
    return (f'<li><b>{escape(order["restaurant"])}</b><code>{escape(order["order_id"])}</code><span>{escape(items_of(order))}</span>'
            f'<i class="{escape(order["status"])}">{escape(TEXT["order"]["status"][order["status"]])}</i>{refunded}</li>')


# ---------- home ----------

def home_page():
    home, how, limits = TEXT["home"], TEXT["how_it_works"], TEXT["limits"]
    left, right = st.columns([1.05, 1], gap="medium", vertical_alignment="center")
    with left:
        st.html('<h1 class="big hero">' + "<br>".join(map(escape, home["heading"])) + "</h1>"
                f'<p class="chip blue">{escape(home["line"])}</p><p class="lead">{escape(home["text"])}</p>')
        with st.container(horizontal=True, key="hero"):
            st.page_link(PAGES["order"], label=home["primary"])
            st.page_link(PAGES["deliver"], label=home["secondary"])
    right.html(picture("hero.svg", "hero-art"))

    st.html(f'<h2 class="mid">{escape(how["heading"])}</h2><ol class="steps">'
            + "".join(f"<li><b>{escape(s['title'])}</b>{escape(s['text'])}</li>" for s in how["steps"]) + "</ol>")

    st.html(f'<h2 class="mid">{escape(home["parts_heading"])}</h2>')
    with st.container(key="parts"):
        for part in home["parts"]:
            about, link = st.columns([4, 1], vertical_alignment="center")
            about.html(f"<p><b>{escape(part['title'])}</b>{escape(part['text'])}</p>")
            if part["page"]:
                link.page_link(PAGES[part["page"]], label=part["link"])

    left, right = st.columns(2, gap="large")
    left.html(f'<h2 class="mid">{escape(limits["heading"])}</h2><ul class="checks">' + "".join(f"<li>{escape(i)}</li>" for i in limits["items"]) + "</ul>")
    right.html(f'<h2 class="mid">{escape(TEXT["team"]["heading"])}</h2><ul class="tabs">'
               + "".join(f"<li><b>{escape(m['name'])}</b><span>{escape(m['part'])}</span></li>" for m in TEXT["team"]["members"])
               + f'</ul><p class="quiet">{escape(TEXT["team"]["text"])}</p>')


# ---------- the customer's side: order, follow it, raise an issue ----------

def change_cart(name, by):
    cart = st.session_state.setdefault("cart", {})
    cart[name] = max(0, min(9, cart.get(name, 0) + by))


def place_order(person, restaurant, tip):
    st.session_state.about = demo().place(person, restaurant, st.session_state.cart, tip)
    st.session_state.cart = {}


def ask_support(text, order_id=None):
    """Open the chat with this message already sent."""
    st.session_state.update(pending=text, about=order_id, side="customer" if order_id else st.session_state.side)
    st.switch_page(PAGES["ask"])


def menu(person, first):
    words = TEXT["order"]
    st.html(f'<h2 class="mid">{escape(words["menu_heading" if first else "menu_again"])}</h2>')
    restaurant = st.pills(words["menu_heading"], list(MENU), default=list(MENU)[0], required=True, key="restaurant", label_visibility="collapsed",
                          on_change=st.session_state.update, kwargs={"cart": {}})
    dishes, basket = st.columns([1.5, 1], gap="large")
    cart = {n: q for n, q in st.session_state.setdefault("cart", {}).items() if q}
    with dishes.container(key="menu"):
        for name, price in MENU[restaurant].items():
            about, button = st.columns([3, 1], vertical_alignment="center")
            about.html(f"<p><b>{escape(name)}</b>{money(price)}</p>")
            with button.container(horizontal=True, horizontal_alignment="right", vertical_alignment="center", gap="small"):
                if cart.get(name):
                    st.button("", icon=":material/remove:", key=f"less{name}", help=f"{words['less']} {name}", on_click=change_cart, args=(name, -1))
                    st.html(f'<p class="count">{cart[name]}</p>', width="content")
                    st.button("", icon=":material/add:", key=f"more{name}", help=f"{words['more']} {name}", on_click=change_cart, args=(name, 1))
                else:
                    st.button(words["add"], key=f"add{name}", on_click=change_cart, args=(name, 1))
    with basket.container(key="basket"):
        st.html(f'<h2>{escape(words["basket"])}</h2>')
        if not cart:
            st.html(f'<p class="lead">{escape(words["basket_empty"])}</p>')
            return
        tip = st.pills(words["tip"], [0.0, 2.0, 3.0, 5.0], default=3.0, required=True, format_func=lambda t: md(f"${t:.0f}") if t else words["no_tip"], key="tip")
        sums = world.bill(restaurant, cart, tip)
        lines = [(f"{q} {n}", MENU[restaurant][n] * q) for n, q in cart.items()] + [(words["bill"][k], sums[k]) for k in ("delivery_fee", "service_fee", "tip") if sums[k]]
        st.html('<dl class="bill">' + "".join(f"<div><dt>{escape(k)}</dt><dd>{money(v)}</dd></div>" for k, v in lines)
                + f'<div class="sum"><dt>{escape(words["bill"]["total"])}</dt><dd>{money(sums["total"])}</dd></div></dl>')
        st.button(words["place"], type="primary", width="stretch", on_click=place_order, args=(person, restaurant, tip))
        st.html(f'<p class="quiet">{escape(words["fast"])}</p>')


@st.fragment(run_every=1)
def tracker(person, order_id):
    """The order on its way. Redrawn every second until it's over."""
    words, order = TEXT["order"], demo().orders(order_id=order_id)[0]
    if order["stage"] == "done":
        st.rerun()
    with st.container(key="tracker"):
        left, right = st.columns([1.5, 1], gap="large")
        left.html(f'<h2>{escape(headline(order))}</h2><p class="chip blue">{escape(arriving(order))}</p>{map_of(order)}<ul class="orders">{order_line(order)}</ul>')
        right.html(f'<h2>{escape(words["updates"])}</h2>{timeline(person["id"], order_id)}')
        with right.container(horizontal=True):
            if order["stage"] == "placed":
                st.button(words["cancel"], on_click=demo().cancel, args=(order_id,))
            if st.button(words["where"], key=f"where{order_id}"):
                ask_support(words["where_text"].replace("{order}", order_id), order_id)


def issue_text(issue, items, order):
    """The message that goes to the assistant, in the customer's voice."""
    text = TEXT["order"]["issues"][issue]["text"].replace("{order}", order["order_id"])
    return text.replace("{items}", " and ".join([", ".join(items[:-1])] * (len(items) > 1) + items[-1:]))


def finished(order, newest):
    """An order that is over, with a way to raise an issue about it."""
    words, oid = TEXT["order"], order["order_id"]
    with st.container(key=f"past{oid}"):
        about, button = st.columns([3, 1], vertical_alignment="center")
        about.html(f'<h3>{escape(headline(order))}</h3><p class="quiet">{escape(arriving(order))}</p><ul class="orders">{order_line(order)}</ul>')
        if order["status"] == "cancelled_by_customer":
            return
        with button.popover(words["raise"], type="primary" if newest else "secondary", width="stretch"):
            arrived = bool(order["delivered_at"])
            choices = [k for k, i in words["issues"].items() if i["arrived"] == arrived]
            issue = st.pills(words["what"], choices, format_func=lambda k: words["issues"][k]["label"], key=f"issue{oid}")
            items = []
            if issue and "{items}" in words["issues"][issue]["text"]:
                items = st.pills(words["which"], [i["name"] for i in json.loads(order["items"])], selection_mode="multi", key=f"items{oid}")
            ready = issue and (items or "{items}" not in words["issues"][issue]["text"])
            if st.button(words["send"], key=f"send{oid}", type="primary", disabled=not ready):
                ask_support(issue_text(issue, items, order), oid)


def order_page():
    words, person = TEXT["order"], st.session_state.get("customer")
    if not person:
        title, art = st.columns([1.2, 1], gap="large", vertical_alignment="center")
        with title:
            heading(words["heading"], words["lead"])
            name_form(["customer"])
        art.html(picture("hero.svg", "hero-art"))
        return
    st.session_state.side = "customer"
    hello(person, "customer")
    orders = demo().orders(customer_id=person["id"])
    for order in orders:
        if order["stage"] != "done":
            tracker(person, order["order_id"])
            break  # the newest one. The others show up below once they're done
    past = [o for o in orders if o["stage"] == "done"]
    for n, order in enumerate(past[:1]):
        finished(order, newest=n == 0)
    menu(person, first=not orders)
    if past[1:]:
        st.html(f'<h2 class="mid">{escape(words["earlier"])}</h2>')
        for order in past[1:]:
            finished(order, newest=False)


# ---------- the courier's side ----------

def act(person, order_id, action):
    if not demo().act(person, order_id, action):
        st.toast(TEXT["deliver"]["too_late"])


@st.fragment(run_every=1)
def courier_desk(person):
    words, oid = TEXT["deliver"], None
    job, offer, online = demo().job(person["id"]), demo().offer(person["id"]), demo().online(person["id"])
    left, right = st.columns([1.5, 1], gap="large")
    with left.container(key="job"):
        order = job or offer
        if not order:
            st.html(f'<h2>{escape(words["waiting" if online else "offline"])}</h2><p class="lead">{escape(words["waiting_text" if online else "offline_text"])}</p>')
            st.button(words["go_offline" if online else "go_online"], on_click=demo().set_online, args=(person["id"], not online), type="secondary" if online else "primary")
        else:
            oid, stage = order["order_id"], order["stage"] if job else "offer"
            st.html(f'<h2>{escape(words["stages"][stage].replace("{restaurant}", order["restaurant"]).replace("{customer}", order["customer_name"]))}</h2>'
                    f'<p class="chip {"pink" if offer else "blue"}">{escape(arriving(order) if job else words["earn"].replace("{pay}", money(world.pay(order))).replace("{miles}", str(order["miles"])))}</p>'
                    f'{map_of(order)}<ul class="orders">{order_line(order)}</ul>')
            # every button is always in the same place, so nothing jumps when the order moves on
            with st.container(horizontal=True):
                if offer:
                    st.button(words["accept"], type="primary", on_click=act, args=(person, oid, "accept"))
                    st.button(words["pass"], on_click=act, args=(person, oid, "pass"))
                elif stage in ("cooking", "ready"):
                    st.button(words["pick_up"], type="primary", disabled=stage == "cooking", on_click=act, args=(person, oid, "pick_up"))
                else:
                    st.button(words["hand_over"], type="primary", disabled=stage == "riding", on_click=act, args=(person, oid, "hand_over"))
            if job:
                st.html(f'<p class="label">{escape(words["problem"])}</p>')
                with st.container(horizontal=True, gap="small"):
                    if stage in ("cooking", "ready"):
                        st.button(words["closed"], on_click=act, args=(person, oid, "closed"))
                    if stage in ("ready", "riding"):
                        st.button(words["delay"], disabled=bool(order["delayed"]), on_click=act, args=(person, oid, "delay"))
                    if stage in ("riding", "at_door"):
                        st.button(words["give_up"], on_click=act, args=(person, oid, "give_up"))
    with right:
        done = [o for o in demo().orders(courier_id=person["id"]) if o["stage"] == "done"]
        paid = [o for o in done if o["status"] in ("delivered", "late", "restaurant_closed")]
        st.html(f'<h2>{escape(words["earnings"])}</h2><p class="total">{money(sum(map(world.pay, paid)))}</p><p class="quiet">{escape(words["earnings_note"])}</p>'
                f'<ul class="orders">{"".join(order_line(o) for o in done[:5])}</ul>')


def deliver_page():
    words, person = TEXT["deliver"], st.session_state.get("courier")
    if not person:
        title, art = st.columns([1.2, 1], gap="large", vertical_alignment="center")
        with title:
            heading(words["heading"], words["lead"])
            name_form(["courier"])
        art.html(f'<div class="map"><div class="rider still">{picture("scooter.svg")}</div></div>')
        return
    st.session_state.side = "courier"
    hello(person, "courier")
    courier_desk(person)


# ---------- support: the assistant ----------

@st.fragment(run_every=1)
def my_orders(person):
    """The sidebar card: which order the chat is about, and where it is right now."""
    orders = demo().orders(customer_id=person["id"])
    if not orders:
        st.html(f'<p class="quiet">{escape(CHAT["no_orders"])}</p>')
        return
    about = st.session_state.get("about") or orders[0]["order_id"]
    for order in orders[:4]:
        chosen = order["order_id"] == about
        with st.container(key=f"mine{'now' if chosen else ''}{order['order_id']}"):
            when = arriving(order)
            st.html(f'<ul class="orders">{order_line(order)}</ul>' + (f'<p class="quiet">{escape(when)}</p>' if chosen and when else ""))
            if not chosen:
                st.button(CHAT["about_this"], key=f"about{order['order_id']}", type="tertiary", on_click=st.session_state.update, kwargs={"about": order["order_id"]})


@st.fragment(run_every=2)
def listen(person, drawn):
    """Redraw the chat when someone on the team writes back or closes the case."""
    if (demo().chat_length(person["id"]), demo().with_team(person["id"])) != drawn:
        st.rerun()


def show_reply(record, number, latest):
    st.markdown(md(ticket.without_ids(record["reply"])))
    badge = CHAT["badges"][record["status"]]
    text = badge["text"]
    if record["error"]:
        text = CHAT["errors"]["check_failed"]
    elif record["status"] != "escalated" and any("escalation_id" in c["output"] for c in record["tool_calls"]):
        text = CHAT["agent_handoff"]
    st.html(f'<p class="status {record["status"]}"><b>{escape(badge["label"])}</b>{escape(text)}</p>')
    with st.container(horizontal=True, gap="small"):
        for article_id in record["sources"]:
            article = articles()[article_id]
            with st.popover(article["title"], type="tertiary", icon=":material/article:"):
                st.markdown(md(article["text"].replace("## ", "#### ")))
        if not latest:
            st.button(CHAT["details_button"], key=f"show{number}", type="tertiary", on_click=st.session_state.update, kwargs={"shown": number})


def about_order(text, person, earlier):
    """The app knows which order is open on the screen, so the customer doesn't have to type its number. The assistant is told once."""
    orders = [o["order_id"] for o in demo().orders(customer_id=person["id"])]
    order_id = st.session_state.get("about") or (orders[0] if orders else None)
    said = [n for m in [*earlier, {"role": "user", "content": text}] if m["role"] == "user" for n in re.findall(r"\b\d{4}\b", m["content"])]
    return text if not order_id or re.search(r"\b\d{4}\b", text) or said[-1:] == [order_id] else f"{text} (This is about my order {order_id}.)"


def ask(text, person, side, setup, panel):
    """Send the question, show each step in the panel while it happens, and keep the record."""
    with st.chat_message("user"):
        st.markdown(md(text))
    earlier = demo().chat(person["id"])
    sent = about_order(text, person, earlier) if side == "customer" else text
    history = [{"role": "user" if m["role"] == "user" else "assistant", "content": (CHAT["team_wrote"] if m["role"] == "team" else "") + m["content"]} for m in earlier]
    history.append({"role": "user", "content": sent})
    last_case = demo().last_case()
    with st.chat_message("assistant"):
        try:
            with st.spinner(CHAT["working"]):
                for known in live.run(history, role=side, customer_id=person["id"] if side == "customer" else None, setup=setup):
                    if "status" not in known:
                        panel.html(ticket.progress(known, CHAT, titles()))
        except Exception:
            traceback.print_exc()  # in the terminal. The question isn't saved, so it can be sent again
            panel.empty()
            st.error(CHAT["errors"]["no_connection"])
            return
        show_reply(known, len(history), latest=True)
    panel.html(ticket.draw(known, CHAT, titles(), fresh=True))
    demo().say(person["id"], "user", sent, shown=text)
    demo().say(person["id"], "assistant", known["reply"], record=known)
    demo().open_cases(person["id"], after=last_case)
    for paid in (c["output"] for c in known["tool_calls"] if "refund_id" in c["output"]):
        demo().tell(person["id"], ticket.order_of(known), CHAT["refund_update"][paid["method"]].replace("{amount}", money(paid["amount"])))
    st.session_state.pop("shown", None)


def ask_page():
    side = st.session_state.get("side")
    person = st.session_state.get(side) if side else None
    if not person:
        title, art = st.columns([1.2, 1], gap="large", vertical_alignment="center")
        with title:
            heading(CHAT["heading"], CHAT["signed_out"])
            name_form(["customer", "courier"])
        art.html(picture("bell.svg", "hero-art"))
        return

    # Streamlit forgets a widget's choice when you visit another page, so this one is kept under a second name
    st.session_state.setdefault("setup", st.session_state.get("kept_setup", "C"))
    with st.sidebar:
        st.html(f'<h2>{escape(person["name"])}</h2><p class="quiet">{escape(CHAT["sides"][side])}</p>')
        if side == "customer":
            my_orders(person)
        setup = st.radio(CHAT["setup_label"], list(CHAT["setups"]), key="setup", format_func=lambda s: CHAT["setups"][s]["name"],
                         captions=[s["text"] for s in CHAT["setups"].values()])
        st.button(CHAT["reset_button"], on_click=demo().clear_chat, args=(person["id"],), width="stretch")
        st.button(TEXT["sign_in"]["out"], on_click=sign_out, args=(side,), type="tertiary")
    st.session_state.kept_setup = setup

    if not os.environ.get("OPENAI_API_KEY") and not os.environ.get("DELIVERYDESK_BASE_URL"):
        st.error(CHAT["errors"]["no_key"])
        return

    messages = demo().chat(person["id"])
    with st.container(key="desk"):
        left, right = st.columns([1.2, 1], gap="medium")
    with left:
        thread = st.container(key="thread", height=600, border=False, autoscroll=True)  # style.css makes it fill the window
        with_team = demo().with_team(person["id"])
        typed = st.chat_input(CHAT["input_placeholder"]["team" if with_team else side])
    with right.container(key="route", height=600, border=False, autoscroll=True):
        st.html(f'<h2>{escape(CHAT["thinking"]["heading"])}</h2>')
        panel = st.empty()
    text = st.session_state.pop("pending", None) or (typed or "").strip()
    if text and with_team:  # it goes to the person in the team inbox, not to the assistant
        demo().say(person["id"], "user", text)
        messages, text = demo().chat(person["id"]), ""
    with thread:
        start = st.empty()  # its own slot, so the starter questions are gone the moment one is asked
        if not messages and not text:
            start = start.container()
            start.html(f'<h1 class="big">{escape(CHAT["heading"])}</h1><p class="lead">{escape(CHAT["intro"][side])}</p>')
            with start.container(key="starters"):
                for n, question in enumerate(CHAT["starters"][side]):
                    st.button(md(question), key=f"starter{n}", on_click=st.session_state.update, kwargs={"pending": question}, width="stretch")
            panel.html(f'<p class="lead">{escape(CHAT["thinking"]["empty"])}</p><ol class="route blank">'
                       + "".join(f'<li class="stop"><h3>{escape(s)}</h3></li>' for s in CHAT["thinking"]["plan"]) + "</ol>")
        answered = [n for n, m in enumerate(messages) if m["record"]]
        for n, m in enumerate(messages):
            with st.chat_message("user" if m["role"] == "user" else "assistant"):
                if m["record"]:
                    show_reply(m["record"], n, latest=n == answered[-1] and not text)
                else:
                    if m["role"] == "team":
                        st.html(f'<p class="status team"><b>{escape(CHAT["team_label"])}</b></p>')
                    st.markdown(md(m["shown"]))
        if text:
            ask(text, person, side, setup, panel)
        elif answered:
            shown = st.session_state.get("shown")
            panel.html(ticket.draw(messages[shown if shown in answered else answered[-1]]["record"], CHAT, titles()))
    listen(person, (demo().chat_length(person["id"]), demo().with_team(person["id"])))


# ---------- team inbox ----------

@st.cache_data
def test_run_cases():
    """Cases the assistant handed over during our final test, so the inbox isn't empty before the demo."""
    words, found = TEXT["inbox"], []
    for r in load_jsonl(RESULTS / "C.jsonl"):
        if not r["db"]["escalated"]:
            continue
        summary = next((c["arguments"].get("summary") for c in r["tool_calls"] if c["name"] == "escalate_to_human"), None)
        why = ticket.objections(r["attempts"][-1])[0][1] if r["status"] == "escalated" and not summary else ""
        found.append({"id": f"T{len(found) + 1}", "order_id": (r["condensed"]["order_id"] or "").lstrip("#") or None, "live": False,
                      "summary": summary or f"{words['blocked']} {why}", "chat": [*r["history"], {"role": "assistant", "content": r["reply"]}]})
    return found


def live_cases():
    known, found = demo().cases(), []
    for e in demo().rows("SELECT * FROM escalations ORDER BY id DESC"):
        case = known.get(str(e["id"]), {})
        chat = [{"role": m["role"], "content": m["shown"]} for m in demo().chat(case["person_id"])] if case.get("person_id") else []
        found.append({"id": str(e["id"]), "order_id": e["order_id"], "live": True, "summary": e["summary"], "chat": chat, "person": case.get("person_id"), "name": case.get("name")})
    return found


def write_back(case):
    """The team's reply lands in the customer's chat, and they get a notification."""
    text = st.session_state[f"reply{case['id']}"].strip()
    if text:
        demo().say(case["person"], "team", text)
        demo().tell(case["person"], case["order_id"], TEXT["inbox"]["told"])


def close_case(case):
    demo().solve(case["id"], not case["solved"])
    if case.get("person") and not case["solved"]:
        demo().tell(case["person"], case["order_id"], TEXT["inbox"]["closed"])


@st.fragment(run_every=2)
def inbox():
    words, known = TEXT["inbox"], demo().cases()
    cases = live_cases() + test_run_cases()
    for c in cases:
        c["safety"] = bool(SAFETY.search(c["summary"] + " " + " ".join(m["content"] for m in c["chat"] if m["role"] == "user")))
        c["solved"] = bool(known.get(c["id"], {}).get("solved"))
    waiting = [c for c in cases if not c["solved"]]
    view = st.segmented_control(words["filter_label"], ["waiting", "solved"], default="waiting", required=True, key="view", label_visibility="collapsed",
                                format_func=lambda v: f"{words[v]} ({len(waiting) if v == 'waiting' else len(cases) - len(waiting)})")
    shown = sorted([c for c in cases if c["solved"] == (view == "solved")], key=lambda c: (not c["live"], not c["safety"]))
    if not shown:
        st.info(words["nothing_waiting"] if view != "solved" else words["nothing_solved"])
        return
    queue, detail = st.columns([1, 1.5], gap="medium")
    chosen = next((c for c in shown if c["id"] == st.session_state.get("case")), shown[0])
    with queue.container(key="queue"):
        for n, c in enumerate(shown):
            if not c["live"] and (n == 0 or shown[n - 1]["live"]):
                st.html(f'<p class="label">{escape(words["test_heading"])}</p>')
            asked = next((m["content"] for m in reversed(c["chat"]) if m["role"] == "user"), c["summary"])
            tags = " ".join([f":primary-badge[{words['live']}]"] * c["live"] + [f":red-badge[{words['safety']}]"] * c["safety"])
            who = md(c.get("name") or f"{words['case']} {c['id']}")
            st.button(f"**{who}** {tags}  \n{md(asked[:90] + ('…' if len(asked) > 90 else ''))}", key=f"case{c['id']}", width="stretch",
                      type="primary" if c is chosen else "secondary", on_click=st.session_state.update, kwargs={"case": c["id"]})
    with detail.container(key="case"):
        st.html(f'<h2>{escape(words["case"])} {escape(chosen["id"])}</h2><p class="quiet">{escape(words["from_demo"] if chosen["live"] else words["from_test"])}</p>'
                f'<h3>{escape(words["why"])}</h3><p>{escape(chosen["summary"])}</p>')
        order = demo().rows("SELECT * FROM orders WHERE order_id = ?", chosen["order_id"]) if chosen["order_id"] else []
        if order:
            o = order[0]
            facts = {words["order"]: o["order_id"], words["customer"]: o["customer_name"], words["courier"]: o["courier_name"], words["items"]: items_of(o),
                     words["total"]: money(o["total"]), words["status"]: TEXT["order"]["status"][o["status"]]}
            st.html('<dl class="facts">' + "".join(f"<div><dt>{escape(k)}</dt><dd>{escape(v)}</dd></div>" for k, v in facts.items()) + "</dl>")
        if chosen["chat"]:
            talk = "".join(f'<li class="{m["role"]}">{escape(ticket.plain(m["content"]))}</li>' for m in chosen["chat"])
            st.html(f'<h3>{escape(words["conversation"])}</h3><ul class="talk">{talk}</ul>')
        if chosen.get("person"):
            st.chat_input(words["reply"].replace("{name}", chosen["name"]), key=f"reply{chosen['id']}", on_submit=write_back, args=(chosen,))
        st.button(words["reopen" if chosen["solved"] else "solve"], type="secondary", on_click=close_case, args=(chosen,))


def inbox_page():
    title, art = st.columns([3, 1], vertical_alignment="bottom")
    with title:
        heading(TEXT["inbox"]["heading"], TEXT["inbox"]["lead"])
    art.html(picture("bell.svg", "small-art"))
    inbox()


# ---------- help centre ----------

def find_articles(query, audience):
    """Plain word search, so it is free and works without a key. Titles count more than the text."""
    wanted = {w[:-1] if w.endswith("s") else w for w in re.findall(r"[a-z0-9$]{3,}", query.lower())}
    scored = []
    for i, a in articles().items():
        if a["audience"] == audience:
            score = sum(3 * (w in a["title"].lower()) + (w in a["text"].lower()) for w in wanted)
            if score or not wanted:
                scored.append((score, i))
    return [i for score, i in sorted(scored, key=lambda x: -x[0])][:8 if wanted else None]


def help_page():
    words = TEXT["help"]
    title, art = st.columns([3, 1], vertical_alignment="bottom")
    with title:
        heading(words["heading"], words["lead"].replace("{n}", str(len(articles()))))
    art.html(picture("binders.svg", "small-art"))
    search, who = st.columns([2.4, 1], vertical_alignment="bottom")
    query = search.text_input(words["search"], placeholder=words["placeholder"], label_visibility="collapsed")
    audience = who.segmented_control(words["audience"], list(CHAT["roles"]), default="customer", format_func=CHAT["roles"].get, label_visibility="collapsed") or "customer"
    found = find_articles(query, audience)
    if not found:
        st.info(words["nothing"])
        return
    index, page = st.columns([1, 1.5], gap="medium")
    chosen = st.session_state.get("article") if st.session_state.get("article") in found else found[0]
    with index.container(key="index"):
        category = None
        for i in found:
            a = articles()[i]
            if not query and a["category"] != category:
                category = a["category"]
                st.html(f'<p class="label">{escape(category)}</p>')
            st.button(a["title"], key=f"open{i}", type="primary" if i == chosen else "tertiary", width="stretch", on_click=st.session_state.update, kwargs={"article": i})
    with page.container(key="article_page"):
        a = articles()[chosen]
        st.html(f"<h2>{escape(a['title'])}</h2>")
        st.markdown(md(a["text"].replace("## ", "#### ")))
        if a["policy"] != "none":
            st.html(f'<p class="quiet">{escape(words["rules"])} {escape(a["policy"])}. {escape(words["article"])} {escape(chosen)}.</p>')
        st.page_link(PAGES["ask"], label=words["ask"])


# ---------- results ----------

def number(row, column):
    value = row.get(column)
    if pd.isna(value):
        return "n/a"
    if f"{column}_low" in row:
        return f"{value:.0%}<small>{row[column + '_low']:.0%} to {row[column + '_high']:.0%}</small>"
    return f"${value:.4f}" if column.endswith("usd") else f"{value:.1f}s"


def results_bars(found, names):
    """One bar per setup for the main result, with its 95% range as a thin line."""
    scale, bars = max(0.4, max(r["made_up_high"] for r in found.values())), ""
    for s, r in found.items():
        low, high = r["made_up_low"] / scale, r["made_up_high"] / scale
        bars += f'''<div class="bar{' main' if s == "C" else ''}" role="img" aria-label="{escape(names[s])}: {r['made_up']:.0%}, range {r['made_up_low']:.0%} to {r['made_up_high']:.0%}">
            <span class="name">{escape(names[s])}</span><div class="track"><div class="fill" style="width:{r['made_up'] / scale:.1%}"></div>
            <div class="range" style="left:{low:.1%};width:{high - low:.1%}"></div></div><span class="value">{r['made_up']:.0%}</span></div>'''
    return f'<div class="bars">{bars}</div>'


def results_table(found, names, metrics):
    head = "".join(f'<th scope="col">{escape(names[s])}</th>' for s in found)
    body = "".join(f'<tr><th scope="row">{escape(m["label"])}<small>{escape(m["good"])}</small></th>' + "".join(f"<td>{number(r, m['column'])}</td>" for r in found.values()) + "</tr>"
                   for m in metrics)
    return f'<table class="numbers"><thead><tr><th></th>{head}</tr></thead><tbody>{body}</tbody></table>'


def results_page():
    words = TEXT["results"]
    if not (RESULTS / "summary.csv").exists():
        heading(words["heading"])
        st.info(words["empty_state"])
        return
    summary = pd.read_csv(RESULTS / "summary.csv")
    found = {r["setup"]: r for r in summary.to_dict("records") if r["setup"] in CHAT["setups"]}
    names = {s: CHAT["setups"][s]["result_name"] for s in found}
    heading(words["heading"], words["text"].replace("{answers}", str(int(summary["answers"].min()))))
    if {"A", "C"} <= set(found):
        answer = words["answer"].replace("{A}", f"{found['A']['made_up']:.0%}").replace("{C}", f"{found['C']['made_up']:.0%}")
        overlap = words["overlap"] if found["C"]["made_up_high"] >= found["A"]["made_up_low"] else ""
        st.html(f'<p class="chip blue">{escape(answer)}</p><p class="quiet">{escape(overlap)}</p>')
    st.html(f'<h2>{escape(words["axis"])}</h2>' + results_bars(found, names) + f'<h2>{escape(words["table_heading"])}</h2>' + results_table(found, names, words["metrics"]))
    st.caption(words["caption"] + (" " + words["labelled"] if (ROOT / "eval" / "human_labels.csv").exists() else ""))


nav = TEXT["site"]["nav"]
PAGES = {"home": st.Page(home_page, title=nav["home"], default=True),
         "order": st.Page(order_page, title=nav["order"], url_path="order"), "deliver": st.Page(deliver_page, title=nav["deliver"], url_path="deliver"), "ask": st.Page(ask_page, title=nav["ask"], url_path="ask"),
         "inbox": st.Page(inbox_page, title=nav["inbox"], url_path="inbox"), "help": st.Page(help_page, title=nav["help"], url_path="help"),
         "results": st.Page(results_page, title=nav["results"], url_path="results")}
page = st.navigation(list(PAGES.values()), position="top")
st.set_page_config(page_title=f"{page.title} | {TEXT['site']['name']}" if page is not PAGES["home"] else TEXT["site"]["page_title"], page_icon=str(STATIC / "mark.svg"), layout="wide")
st.html(ROOT / "app" / "style.css")
st.logo(STATIC / "logo.svg", size="large")
try:
    demo()
except RuntimeError:
    st.error(CHAT["errors"]["order_service_down"])
    st.stop()
page.run()
notices(page.url_path)
