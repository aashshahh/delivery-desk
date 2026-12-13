"""Order service: GET /orders/{id}, GET /orders/{id}/eligibility, POST /refunds, POST /escalations.

Run: uv run uvicorn src.order_api:app
"""
import json
import os
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query
from pydantic import BaseModel

from src import policy

DEFAULT_DB = Path(__file__).resolve().parent.parent / "data" / "orders.db"

app = FastAPI(title="DeliveryDesk order service")


def get_conn():
    conn = sqlite3.connect(os.environ.get("DELIVERYDESK_DB", DEFAULT_DB))
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def now_of(conn):
    return datetime.fromisoformat(conn.execute("SELECT value FROM meta WHERE key='now'").fetchone()[0])


def load_order(conn, order_id):
    row = conn.execute("SELECT * FROM orders WHERE order_id=?", (order_id,)).fetchone()
    if not row:
        raise HTTPException(404, f"order {order_id} not found")
    order = dict(row)
    order["items"] = json.loads(order["items"])
    refunds = conn.execute("SELECT * FROM refunds WHERE order_id=?", (order_id,)).fetchall()
    order["refunded_items"] = [n for r in refunds for n in json.loads(r["items"])]
    order["refund_issued"] = round(sum(r["amount"] for r in refunds), 2)
    order["refund_types"] = [r["issue_type"] for r in refunds]
    return order


def evaluate(conn, order, issue_type, item_names):
    now = now_of(conn)
    recent = conn.execute(
        "SELECT COUNT(*) FROM refunds WHERE customer_id=? AND created_at>=?",
        (order["customer_id"], (now - timedelta(days=30)).isoformat()),
    ).fetchone()[0]
    return policy.check(order, issue_type, item_names, recent, now)


class RefundIn(BaseModel):
    order_id: str
    issue_type: str
    item_names: list[str] = []
    method: str | None = None  # "credit" or "cash"; only needed when the customer gets to choose


class EscalationIn(BaseModel):
    summary: str
    order_id: str | None = None
    conversation: str = ""


@app.get("/orders/{order_id}")
def get_order(order_id: str, conn=Depends(get_conn)):
    return load_order(conn, order_id)


@app.get("/orders/{order_id}/eligibility")
def get_eligibility(order_id: str, issue_type: str, item_names: list[str] = Query(default=[]), conn=Depends(get_conn)):
    return evaluate(conn, load_order(conn, order_id), issue_type, item_names)


@app.post("/refunds")
def post_refund(body: RefundIn, conn=Depends(get_conn)):
    # Re-check here so a refund can only be issued when policy approves it, whatever the caller claims.
    order = load_order(conn, body.order_id)
    result = evaluate(conn, order, body.issue_type, body.item_names)
    if result["decision"] != "approve":
        raise HTTPException(409, result)
    method = result["method"]
    if method == "customer_choice":
        method = body.method
        if method not in ("credit", "cash"):
            raise HTTPException(422, "method must be 'credit' or 'cash'; ask the customer which they want")
    elif body.method not in (None, method):
        raise HTTPException(422, f"this refund can only be paid as {method}")
    cur = conn.execute(
        "INSERT INTO refunds (order_id, customer_id, amount, method, issue_type, items, rule_ids, created_at) VALUES (?,?,?,?,?,?,?,?)",
        (order["order_id"], order["customer_id"], result["amount"], method, body.issue_type,
         json.dumps(body.item_names if body.issue_type in policy.ITEM_ISSUES else []),
         json.dumps(result["rule_ids"]), now_of(conn).isoformat()),
    )
    conn.commit()
    return {**result, "method": method, "refund_id": cur.lastrowid}


@app.post("/escalations")
def post_escalation(body: EscalationIn, conn=Depends(get_conn)):
    if body.order_id:
        load_order(conn, body.order_id)  # 404 if the id is made up
    cur = conn.execute(
        "INSERT INTO escalations (order_id, summary, conversation, created_at) VALUES (?,?,?,?)",
        (body.order_id, body.summary, body.conversation, now_of(conn).isoformat()),
    )
    conn.commit()
    return {"escalation_id": cur.lastrowid, "status": "queued for a human agent"}
