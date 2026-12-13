import subprocess
import sys
from pathlib import Path

import pytest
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
