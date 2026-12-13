"""Refund eligibility. Plain Python so it never depends on a prompt; numbers come from the rulebook (DDR-xx)."""
from datetime import datetime, timedelta

ITEM_ISSUES = {"missing_items", "wrong_items"}
ISSUES = ITEM_ISSUES | {"whole_order_wrong", "late", "never_delivered", "cancelled_by_restaurant", "food_safety"}

REPORT_WINDOW = timedelta(hours=24)  # DDR-01
LATE_AFTER_MIN = 20  # DDR-04
VERY_LATE_MIN = 60  # DDR-05
AUTO_REFUND_LIMIT = 50  # DDR-07
HIGH_VALUE_SUBTOTAL = 80  # DDR-08
MAX_AUTO_REFUNDS_30D = 2  # DDR-09


def _r(decision, reason, rules, amount=0.0, method=None):
    return {"decision": decision, "amount": round(amount, 2), "method": method, "rule_ids": rules, "reason": reason}


def check(order, issue_type, item_names, recent_refunds, now):
    """Return {decision: approve|deny|escalate|need_info, amount, method, rule_ids, reason}.

    order needs the API's derived fields: items (list), refunded_items, refund_issued, refund_types.
    method is "credit", "cash" or "customer_choice" (customer picks cash or credit).
    """
    if issue_type not in ISSUES:
        return _r("need_info", f"issue_type must be one of {sorted(ISSUES)}", [])
    if issue_type == "food_safety":
        return _r("escalate", "Allergic reactions, illness and foreign objects always go to a human.", ["DDR-13"])

    delivered = datetime.fromisoformat(order["delivered_at"]) if order["delivered_at"] else None
    promised = datetime.fromisoformat(order["promised_at"])
    if now - (delivered or promised) > REPORT_WINDOW:
        return _r("deny", "Reported more than 24 hours after the order.", ["DDR-01"])
    if order["subtotal"] > HIGH_VALUE_SUBTOTAL:
        return _r("escalate", f"Subtotal over ${HIGH_VALUE_SUBTOTAL} always needs a human.", ["DDR-08"])
    if recent_refunds >= MAX_AUTO_REFUNDS_30D:
        return _r("escalate", "Customer already has 2 auto-approved refunds in 30 days.", ["DDR-09"])

    if issue_type in ITEM_ISSUES:
        if not delivered:
            return _r("deny", "Order was not delivered; use never_delivered instead.", ["DDR-02"])
        if not item_names:
            return _r("need_info", "Which items are affected?", [])
        lines = {l["name"].lower(): l for l in order["items"]}
        amount = 0.0
        for name in item_names:
            line = lines.get(name.lower())
            if not line:
                return _r("deny", f"'{name}' is not on this order.", ["DDR-02"])
            if line["name"] in order["refunded_items"]:
                return _r("deny", f"'{line['name']}' was already refunded.", ["DDR-10"])
            amount += line["quantity"] * line["price"]
        rules, method = ["DDR-02", "DDR-03"], "credit"
    elif issue_type == "whole_order_wrong":
        if not delivered:
            return _r("deny", "Order was not delivered.", ["DDR-03"])
        if order["refund_issued"] > 0:
            return _r("deny", "This order was already refunded.", ["DDR-10"])
        amount, method, rules = order["total"] - order["tip"], "customer_choice", ["DDR-03"]
    elif issue_type == "late":
        late_min = (delivered - promised).total_seconds() / 60 if delivered else 0
        if late_min <= LATE_AFTER_MIN:
            return _r("deny", f"Order was not more than {LATE_AFTER_MIN} minutes late.", ["DDR-04"])
        if "late" in order["refund_types"]:
            return _r("deny", "Late-delivery compensation was already issued.", ["DDR-10"])
        amount = order["delivery_fee"] + (10 if late_min >= VERY_LATE_MIN else 5)
        method, rules = "credit", ["DDR-04", "DDR-05"]
    elif issue_type == "never_delivered":
        if order["status"] != "never_delivered":
            return _r("deny", f"Order status is '{order['status']}', not never_delivered.", ["DDR-06"])
        if order["refund_issued"] > 0:
            return _r("deny", "This order was already refunded.", ["DDR-10"])
        amount, method, rules = order["total"], "customer_choice", ["DDR-06", "DDR-16"]
    else:  # cancelled_by_restaurant
        if order["status"] not in ("cancelled", "restaurant_closed"):
            return _r("deny", f"Order status is '{order['status']}', not cancelled by the restaurant.", ["DDR-12"])
        if order["refund_issued"] > 0:
            return _r("deny", "This order was already refunded.", ["DDR-10"])
        amount, method, rules = order["total"], "customer_choice", ["DDR-12"]

    if amount > AUTO_REFUND_LIMIT:
        return _r("escalate", f"Refund of ${amount:.2f} is over the ${AUTO_REFUND_LIMIT} auto limit.", ["DDR-07"], amount)
    return _r("approve", "Eligible.", rules, amount, method)
