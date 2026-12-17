"""The four agent tools. Each one calls the order service, so start it first: uv run uvicorn src.order_api:app

agent.py starts these in their own process and passes settings as environment variables: ORDER_API_URL,
DELIVERYDESK_CUSTOMER_ID (who is signed in), DELIVERYDESK_ORDER_ID (the order the chat is about) and DELIVERYDESK_CONVERSATION (the chat, saved when a case is escalated).
"""
import os
from urllib.parse import quote

import httpx


def _call(method, path, **kwargs):
    base = os.environ.get("ORDER_API_URL") or "http://127.0.0.1:8000"
    customer = os.environ.get("DELIVERYDESK_CUSTOMER_ID")
    try:
        r = httpx.request(method, base + path, timeout=10, headers={"X-Customer-Id": customer} if customer else None, **kwargs)
        body = r.json()
    except (httpx.HTTPError, ValueError) as e:  # ValueError: the reply wasn't JSON, e.g. a crash page
        return {"error": f"order service unavailable: {e}"}
    return body if r.is_success else {"error": body.get("detail", body), "status": r.status_code}


def _id(order_id):
    return order_id.strip().lstrip("#")  # customers write "#9001"


def lookup_order(order_id: str) -> dict:
    """Get an order: items, prices, fees, tip, times, status, and any refunds already issued."""
    return _call("GET", f"/orders/{quote(_id(order_id), safe='')}")


def check_refund_eligibility(order_id: str, issue_type: str, item_names: list[str] | None = None) -> dict:
    """Check whether an order qualifies for a refund under company policy. Does not issue anything.

    issue_type is one of:
    missing_items, wrong_items, damaged_items (spilled or damaged packaging), poor_quality (cold or badly made):
    item_names is required. List an item once per affected unit, so two missing fries is ["Fries", "Fries"].
    whole_order_wrong, late, cancelled_by_restaurant, food_safety.
    never_delivered: also for "it says delivered but I never got it" and deliveries to the wrong address.
    Returns decision (approve, deny, escalate or need_info), amount, method, rule_ids and reason.
    """
    return _call("GET", f"/orders/{quote(_id(order_id), safe='')}/eligibility", params={"issue_type": issue_type, "item_names": item_names or []})


def issue_refund(order_id: str, issue_type: str, item_names: list[str] | None = None, method: str | None = None) -> dict:
    """Issue a refund (mock). Only works when check_refund_eligibility says approve.

    When the eligibility method is customer_choice, ask the customer and pass method='credit' or 'cash'.
    """
    return _call("POST", "/refunds", json={"order_id": _id(order_id), "issue_type": issue_type, "item_names": item_names or [], "method": method})


def escalate_to_human(summary: str, order_id: str | None = None) -> dict:
    """Hand the case to a human agent with a short summary. The conversation is attached automatically."""
    conversation = os.environ.get("DELIVERYDESK_CONVERSATION", "")
    # The model sometimes leaves the order id out, so fall back to the one from the chat.
    body = {"summary": summary, "order_id": _id(order_id or os.environ.get("DELIVERYDESK_ORDER_ID") or "") or None, "conversation": conversation}
    result = _call("POST", "/escalations", json=body)
    if result.get("status") == 404 and not order_id:  # the fallback id was wrong, but the case still has to reach a person
        result = _call("POST", "/escalations", json={**body, "order_id": None})
    return result
