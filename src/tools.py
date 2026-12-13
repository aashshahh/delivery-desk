"""The four agent tools. Each one calls the order service, so start it first: uv run uvicorn src.order_api:app"""
import os

import httpx


def _call(method, path, **kwargs):
    base = os.environ.get("ORDER_API_URL", "http://127.0.0.1:8000")
    try:
        r = httpx.request(method, base + path, timeout=10, **kwargs)
    except httpx.HTTPError as e:
        return {"error": f"order service unreachable: {e}"}
    body = r.json()
    return body if r.is_success else {"error": body.get("detail", body), "status": r.status_code}


def lookup_order(order_id: str) -> dict:
    """Get an order: items, prices, fees, tip, times, status, and any refunds already issued."""
    return _call("GET", f"/orders/{order_id}")


def check_refund_eligibility(order_id: str, issue_type: str, item_names: list[str] | None = None) -> dict:
    """Check whether an order qualifies for a refund under company policy. Does not issue anything.

    issue_type is one of: missing_items, wrong_items, whole_order_wrong, late, never_delivered,
    cancelled_by_restaurant, food_safety. item_names is required for missing_items and wrong_items.
    Returns decision (approve, deny, escalate or need_info), amount, method, rule_ids and reason.
    """
    return _call("GET", f"/orders/{order_id}/eligibility", params={"issue_type": issue_type, "item_names": item_names or []})


def issue_refund(order_id: str, issue_type: str, item_names: list[str] | None = None, method: str | None = None) -> dict:
    """Issue a refund (mock). Only works when check_refund_eligibility says approve.

    When the eligibility method is customer_choice, ask the customer and pass method='credit' or 'cash'.
    """
    return _call("POST", "/refunds", json={"order_id": order_id, "issue_type": issue_type, "item_names": item_names or [], "method": method})


def escalate_to_human(summary: str, order_id: str | None = None, conversation: str = "") -> dict:
    """Hand the case to a human agent with a short summary and the conversation so far."""
    return _call("POST", "/escalations", json={"summary": summary, "order_id": order_id, "conversation": conversation})
