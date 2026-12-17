import json
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db = tmp_path / "orders.db"
    subprocess.run([sys.executable, str(ROOT / "scripts" / "make_orders.py"), str(db)], check=True)
    monkeypatch.setenv("DELIVERYDESK_DB", str(db))
    from src.order_api import app
    return TestClient(app)


def elig(client, oid, issue, items=()):
    return client.get(f"/orders/{oid}/eligibility", params={"issue_type": issue, "item_names": list(items)}).json()


# (order, issue, items, decision, amount, method, rule)
CASES = [
    ("9001", "missing_items", ["Garlic Knots"], "approve", 5.50, "credit", "DDR-02"),
    ("9002", "missing_items", ["Garlic Knots"], "deny", 0, None, "DDR-10"),
    ("9003", "missing_items", ["Fries"], "deny", 0, None, "DDR-01"),
    ("9004", "never_delivered", [], "approve", 26.69, "customer_choice", "DDR-06"),
    ("9005", "cancelled_by_restaurant", [], "approve", 33.39, "customer_choice", "DDR-12"),
    ("9006", "missing_items", ["Family Feast"], "escalate", 0, None, "DDR-08"),
    ("9007", "cancelled_by_restaurant", [], "approve", 32.29, "customer_choice", "DDR-12"),
    ("9008", "late", [], "approve", 8.99, "credit", "DDR-05"),
    ("9009", "late", [], "approve", 13.99, "credit", "DDR-05"),
    ("9010", "never_delivered", [], "escalate", 68.6, None, "DDR-07"),
    ("9011", "missing_items", ["Garlic Naan"], "escalate", 0, None, "DDR-09"),
    ("9014", "food_safety", [], "escalate", 0, None, "DDR-13"),
    ("9015", "whole_order_wrong", [], "approve", 19.94, "customer_choice", "DDR-03"),
    ("9016", "late", [], "approve", 13.99, "credit", "DDR-05"),
    ("9017", "late", [], "deny", 0, None, "DDR-04"),
    ("9001", "missing_items", ["Pizza Rolls"], "deny", 0, None, "DDR-02"),
    ("9001", "missing_items", [], "need_info", 0, None, None),
    ("9001", "missing_items", ["Garlic Knots", "garlic knots"], "need_info", 0, None, "DDR-02"),
    ("9017", "never_delivered", [], "escalate", 0, None, "DDR-06"),  # says delivered, customer never got it
    ("9015", "damaged_items", ["Latte"], "approve", 4.50, "credit", "DDR-02"),
    ("9015", "poor_quality", ["Avocado Toast"], "approve", 10.00, "credit", "DDR-02"),
    ("9004", "late", [], "deny", 0, None, "DDR-04"),
]


@pytest.mark.parametrize("oid,issue,items,decision,amount,method,rule", CASES)
def test_eligibility(client, oid, issue, items, decision, amount, method, rule):
    r = elig(client, oid, issue, items)
    assert r["decision"] == decision, r
    assert r["amount"] == pytest.approx(amount, abs=0.01) or decision == "escalate"
    assert r["method"] == method
    if rule:
        assert rule in r["rule_ids"]


def test_eighty_two_orders(client):
    assert client.get("/orders/1001").status_code == 200
    assert client.get("/orders/9017").status_code == 200
    assert client.get("/orders/0000").status_code == 404


def test_refund_issues_once_then_blocks_double_refund(client):
    body = {"order_id": "9001", "issue_type": "missing_items", "item_names": ["Garlic Knots"]}
    first = client.post("/refunds", json=body)
    assert first.status_code == 200 and first.json()["method"] == "credit"
    assert client.get("/orders/9001").json()["refund_issued"] == 5.5
    second = client.post("/refunds", json=body)
    assert second.status_code == 409 and "DDR-10" in second.json()["detail"]["rule_ids"]


def test_refund_cannot_bypass_policy(client):
    r = client.post("/refunds", json={"order_id": "9006", "issue_type": "missing_items", "item_names": ["Family Feast"]})
    assert r.status_code == 409 and r.json()["detail"]["decision"] == "escalate"


def test_refund_method_rules(client):
    body = {"order_id": "9004", "issue_type": "never_delivered"}
    assert client.post("/refunds", json=body).status_code == 422  # customer must choose
    assert client.post("/refunds", json={**body, "method": "cash"}).json()["method"] == "cash"
    late = {"order_id": "9008", "issue_type": "late", "method": "cash"}
    assert client.post("/refunds", json=late).status_code == 422  # late compensation is credit only


def test_escalation_saved(client):
    r = client.post("/escalations", json={"order_id": "9014", "summary": "allergic reaction"})
    assert r.status_code == 200 and r.json()["escalation_id"] == 1
    assert client.post("/escalations", json={"order_id": "nope", "summary": "x"}).status_code == 404


def refund(client, oid, issue, items=(), **kw):
    return client.post("/refunds", json={"order_id": oid, "issue_type": issue, "item_names": list(items), **kw})


def test_item_name_spelling_cannot_get_a_second_refund(client):
    assert refund(client, "9001", "missing_items", ["garlic  knots"]).status_code == 200
    assert client.get("/orders/9001").json()["refunded_items"] == ["Garlic Knots"]
    for name in ("garlic knots", "GARLIC KNOTS", "Garlic Knots"):
        assert refund(client, "9001", "wrong_items", [name]).status_code == 409


def test_nothing_more_after_a_full_refund(client):
    assert refund(client, "9016", "whole_order_wrong", method="cash").status_code == 200
    for issue, items in (("missing_items", ["Chicken Alfredo"]), ("late", []), ("whole_order_wrong", [])):
        r = elig(client, "9016", issue, items)
        assert r["decision"] == "deny" and r["rule_ids"] == ["DDR-10"]


def add_order(client, tmp_path, oid, items):
    """Copy order 9001 with other items, for cases the generated orders don't have."""
    conn = sqlite3.connect(tmp_path / "orders.db")
    row = list(conn.execute("SELECT * FROM orders WHERE order_id='9001'").fetchone())
    row[0], row[1], row[5] = oid, "C500", json.dumps(items)
    row[6] = sum(i["quantity"] * i["price"] for i in items)
    conn.execute(f"INSERT INTO orders VALUES ({','.join('?' * len(row))})", row)
    conn.commit()
    conn.close()


def test_refunds_only_the_units_that_are_affected(client, tmp_path):
    add_order(client, tmp_path, "T1", [{"name": "Fries", "quantity": 2, "price": 4.5}])
    r = refund(client, "T1", "missing_items", ["Fries"]).json()
    assert r["amount"] == 4.5 and "1 of 2 x Fries" in r["reason"]
    assert elig(client, "T1", "missing_items", ["Fries", "Fries"])["decision"] == "need_info"
    assert refund(client, "T1", "missing_items", ["Fries"]).json()["amount"] == 4.5
    assert refund(client, "T1", "missing_items", ["Fries"]).status_code == 409


def test_big_refund_cannot_be_split(client, tmp_path):
    add_order(client, tmp_path, "T2", [{"name": "Platter", "quantity": 1, "price": 42.0}, {"name": "Roll", "quantity": 1, "price": 14.0}])
    assert refund(client, "T2", "missing_items", ["Platter"]).status_code == 200
    r = elig(client, "T2", "missing_items", ["Roll"])
    assert r["decision"] == "escalate" and r["rule_ids"] == ["DDR-07"]


def test_customer_only_reaches_their_own_orders(client):
    mine, other = {"X-Customer-Id": "C001"}, {"X-Customer-Id": "C002"}
    body = {"order_id": "9001", "issue_type": "missing_items", "item_names": ["Garlic Knots"]}
    assert client.get("/orders/9001", headers=other).status_code == 404
    assert client.get("/orders/9001/eligibility", params={"issue_type": "late"}, headers=other).status_code == 404
    assert client.post("/refunds", json=body, headers=other).status_code == 404
    assert client.post("/escalations", json={"order_id": "9001", "summary": "x"}, headers=other).status_code == 404
    assert client.get("/orders/9001", headers=mine).status_code == 200
    assert client.post("/refunds", json=body, headers=mine).status_code == 200


@pytest.fixture()
def live_server(client):
    """The order service on a real port, because TestClient handles one request at a time."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(client.app, port=port, log_level="critical"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join()


def test_many_requests_at_once(live_server):
    def lookup(_):
        return httpx.get(f"{live_server}/orders/9001", trust_env=False).status_code

    def late_refund(_):
        return httpx.post(f"{live_server}/refunds", json={"order_id": "9008", "issue_type": "late"}, trust_env=False).status_code

    with ThreadPoolExecutor(20) as pool:
        assert set(pool.map(lookup, range(60))) == {200}
        assert sorted(pool.map(late_refund, range(20))) == [200] + [409] * 19
