"""The live orders: they move by themselves, couriers can step in, and the refund rules see what really happened."""
import sqlite3

import pytest

from app.world import DELAY, World, arrival, bill, minutes_left, pay
from scripts.make_orders import build
from src import order_api

START = 1766008800.0
PIZZA, KNOTS = "Tony's Pizzeria", {"Garlic Knots": 1}


@pytest.fixture()
def world(tmp_path):
    build(tmp_path / "orders.db")
    return World(tmp_path / "orders.db")


@pytest.fixture()
def aash(world):
    return world.sign_in("customer", "Aash")


def run(world, start, seconds):
    for s in range(int(seconds) + 1):
        world.tick(START + start + s)
    return start + seconds


def decision(world, order_id, issue, items=()):
    """What the assistant's refund check says about this order."""
    conn = sqlite3.connect(world.db)
    conn.row_factory = sqlite3.Row
    result = order_api.evaluate(conn, order_api.load_order(conn, order_id), issue, list(items))
    conn.close()
    return result


def test_the_same_name_comes_back_to_the_same_account(world, aash):
    assert world.sign_in("customer", "  aash ") == aash
    assert world.sign_in("customer", "Sanat")["id"] != aash["id"] and world.sign_in("courier", "Aash")["id"] != aash["id"]


def test_an_order_arrives_on_time_without_a_courier(world, aash):
    oid = world.place(aash, PIZZA, KNOTS, 3.0, START)
    run(world, 0, 10)
    order = world.orders(order_id=oid)[0]
    assert (order["status"], order["courier_name"]) == ("preparing", "Sam") and minutes_left(order) == pytest.approx(22, abs=1.1)
    run(world, 11, 40)
    order = world.orders(customer_id=aash["id"])[0]
    assert order["status"] == "delivered" and order["delivered_at"] <= order["promised_at"]
    told = [u["text"] for u in world.updates(aash["id"])]
    assert told[0].startswith(PIZZA) and told[-1] == "Delivered. Enjoy your food!" and len(told) == 7
    assert decision(world, oid, "missing_items", ["Garlic Knots"])["amount"] == 5.5
    assert decision(world, oid, "late")["decision"] == "deny"


def test_a_real_courier_in_traffic_makes_it_late(world, aash):
    ayush = world.sign_in("courier", "Ayush")
    oid = world.place(aash, PIZZA, KNOTS, 3.0, START)
    t = run(world, 0, 20)
    assert world.offer(ayush["id"])["order_id"] == oid and world.orders(order_id=oid)[0]["courier_id"] is None
    assert world.act(ayush, oid, "accept") and not world.act(ayush, oid, "hand_over")
    assert world.act(ayush, oid, "pick_up") and world.act(ayush, oid, "delay") and not world.act(ayush, oid, "delay")
    expected = arrival(world.orders(order_id=oid)[0])
    run(world, t, 16)
    assert world.orders(order_id=oid)[0]["stage"] == "at_door"
    assert world.act(ayush, oid, "hand_over")
    order = world.orders(order_id=oid)[0]
    assert order["status"] == "late" and order["delivered_at"] == expected.isoformat() and world.job(ayush["id"]) is None
    assert decision(world, oid, "late")["amount"] == 8.99 and DELAY > 20
    assert pay(order) == 7.5


def test_two_couriers_cannot_take_the_same_order(world, aash):
    one, two = world.sign_in("courier", "One"), world.sign_in("courier", "Two")
    oid = world.place(aash, PIZZA, KNOTS, 0, START)
    run(world, 0, 8)
    assert world.act(one, oid, "accept") and not world.act(two, oid, "accept") and not world.act(two, oid, "closed")


@pytest.mark.parametrize("wait, action, status, issue", [(8, "closed", "restaurant_closed", "cancelled_by_restaurant"), (20, "give_up", "never_delivered", "never_delivered")])
def test_food_that_never_comes_is_paid_back(world, aash, wait, action, status, issue):
    ayush = world.sign_in("courier", "Ayush")
    oid = world.place(aash, PIZZA, KNOTS, 2.0, START)
    run(world, 0, wait)
    world.act(ayush, oid, "accept")
    if action == "give_up":
        world.act(ayush, oid, "pick_up")
    assert world.act(ayush, oid, action)
    order = world.orders(order_id=oid)[0]
    assert order["status"] == status
    assert decision(world, oid, issue) | {"reason": ""} == {"decision": "approve", "amount": order["total"], "method": "customer_choice", "rule_ids": decision(world, oid, issue)["rule_ids"], "reason": ""}
    assert bool(world.cases()) == (action == "give_up")  # a person checks that the courier is safe


def test_cancelling_is_free_only_until_the_kitchen_says_yes(world, aash):
    oid, other = world.place(aash, PIZZA, KNOTS, 0, START), world.place(aash, PIZZA, KNOTS, 0, START)
    assert world.cancel(oid)
    assert decision(world, oid, "cancelled_by_restaurant")["decision"] == "deny"  # nothing was charged, so nothing is refunded
    run(world, 0, 8)
    assert not world.cancel(other)


def test_signing_out_or_ignoring_an_offer_never_strands_an_order(world, aash):
    ayush = world.sign_in("courier", "Ayush")
    oid = world.place(aash, PIZZA, KNOTS, 0, START)
    run(world, 0, 8)
    world.act(ayush, oid, "accept")
    world.leave(ayush)
    run(world, 8, 40)
    assert world.orders(order_id=oid)[0]["status"] == "delivered"
    world.sign_in("courier", "Ayush")
    second = world.place(aash, PIZZA, KNOTS, 0, START + 50)
    run(world, 50, 80)
    assert world.orders(order_id=second)[0]["courier_name"] == "Sam"


def test_the_team_takes_over_the_chat_until_the_case_is_solved(world, aash):
    with sqlite3.connect(world.db) as c:
        c.execute("INSERT INTO escalations (summary, created_at) VALUES ('allergy', '')")
    world.open_cases(aash["id"], after=0)
    world.say(aash["id"], "assistant", "I've passed this on.", record={"reply": "x"})
    assert not world.with_team(aash["id"]) and world.cases()["1"]["name"] == "Aash"
    world.say(aash["id"], "team", "Are you ok?")
    world.say(aash["id"], "user", "Yes")
    assert world.with_team(aash["id"])
    world.solve("1")
    assert not world.with_team(aash["id"]) and [m["role"] for m in world.chat(aash["id"])] == ["assistant", "team", "user"]


def test_the_bill_adds_up():
    assert bill(PIZZA, {"Garlic Knots": 2}, 3.0) == {"subtotal": 11.0, "delivery_fee": 3.99, "service_fee": 1.1, "tip": 3.0, "total": 19.09}
