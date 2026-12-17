"""The whole assistant: answer, check, rewrite once, then hand off to a person. Every run is logged to traces/<setup>.jsonl.

run(history, role=None, customer_id=None, setup="C", question_id=None) -> the trace record:
    "reply": str,           # what the user sees
    "status": "unchecked" (setup A) | "passed" | "retried" (passed after one rewrite) | "escalated" (blocked twice)
    "sources": [ids of the articles the reply is based on],
    plus everything in traces/example.jsonl
Setups: A = no guardrail, B = Layer 1 only, C = both layers, D = both layers on the open model.

Try it (order service running in another terminal):
    uv run --env-file .env python -m src.pipeline "Order 9001 came without the garlic knots." --setup C
"""
import argparse
import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

from src import agent
from src.guardrail import ID, check, judge_model, tool_output

SETUPS = ("A", "B", "C", "D")
PRICES = {"gpt-5.4-nano": (0.20, 1.25), "gpt-5.4-mini": (0.75, 4.50)}  # dollars per million input and output tokens, OpenAI, Dec 2026
_write = threading.Lock()


def cost(model, usage):
    """Dollars, or None if we don't have a price for the model."""
    if model not in PRICES:
        return None
    price_in, price_out = PRICES[model]
    return (usage.get("input_tokens", 0) * price_in + usage.get("output_tokens", 0) * price_out) / 1e6


def _refund_text(first):
    """Refunds that already went through, so a blocked reply never hides one from the user."""
    refunds = [o for o in map(tool_output, first["tool_calls"]) if "refund_id" in o]
    return " ".join(f"Your ${r['amount']:.2f} refund has been issued as {'app credit' if r['method'] == 'credit' else 'cash to your original payment method'}."
                    for r in refunds)


def _hand_off(history, first, problems, customer_id):
    """Send the case to a person and return the reply to show instead of the blocked draft."""
    refund = _refund_text(first)
    queued = any("escalation_id" in tool_output(c) for c in first["tool_calls"])  # the agent may have done it already
    if not queued:
        c = first["condensed"]
        body = {
            "summary": f"The guardrail blocked the reply twice. Question: {c['question']} {refund} Problems found: {' '.join(problems)}",
            "order_id": (c["order_id"] or "").strip().lstrip("#") or None,
            "conversation": "\n".join(f"{m['role']}: {m['content']}" for m in history),
        }
        url = (os.environ.get("ORDER_API_URL") or "http://127.0.0.1:8000") + "/escalations"
        headers = {"X-Customer-Id": customer_id} if customer_id else None
        try:
            r = httpx.post(url, json=body, headers=headers, timeout=10)
            if r.status_code == 404:  # the order id was wrong, but a person should still see the case
                r = httpx.post(url, json={**body, "order_id": None}, headers=headers, timeout=10)
            queued = r.is_success
        except httpx.HTTPError:
            pass
    if queued:
        text = "I couldn't confirm the rest of my answer against our policies, so I've passed this" if refund else \
               "I want to be sure you get the right answer, so I've passed this"
        return f"{refund} {text} to a person on our team along with this chat.".strip()
    return f"{refund} I couldn't confirm the answer to this, and I couldn't reach our support team just now. Please try again in a few minutes.".strip()


def _log(record):
    folder = Path(os.environ.get("DELIVERYDESK_TRACES") or agent.ROOT / "traces")
    with _write:  # Streamlit and the evaluation can run several questions at once
        folder.mkdir(parents=True, exist_ok=True)
        with open(folder / f"{record['setup']}.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")


def run(history, role=None, customer_id=None, setup="C", question_id=None):
    if setup not in SETUPS:
        raise ValueError(f"setup must be one of {SETUPS}")
    if (setup == "D") != bool(agent.BASE_URL):
        raise RuntimeError("Setup D runs on the open model, so it needs DELIVERYDESK_BASE_URL and DELIVERYDESK_MODEL. Setups A to C must not have them.")

    started, time_utc = time.perf_counter(), datetime.now(timezone.utc).isoformat(timespec="seconds")
    result = agent.answer(history, role=role, customer_id=customer_id)
    reply, status, error, attempts, judge_usage = result["draft"], "unchecked", None, [], []
    if setup != "A":
        try:
            for status in ("passed", "retried"):
                verdict = check(result["draft"], result["passages"], result["tool_calls"], history, judge=setup != "B")
                attempts.append({"draft": result["draft"], "check": verdict})
                judge_usage.append(verdict["usage"] or {})
                if verdict["passed"]:
                    break
                if status == "passed":
                    result = agent.rewrite(history, result, verdict["problems"])
            else:
                status = "escalated"
        except Exception as e:  # if the check can't run, nothing unchecked gets out
            status, error = "escalated", f"{type(e).__name__}: {e}"
        reply = result["draft"]
        if status == "escalated":
            problems = attempts[-1]["check"]["problems"] if attempts and not error else [f"The check could not run ({error})."]
            reply = _hand_off(history, result, problems, customer_id)
    else:
        attempts.append({"draft": result["draft"], "check": None})

    judged = {k: sum(u.get(k, 0) for u in judge_usage) for k in result["usage"]}
    judge = judge_model() if setup in ("C", "D") else None
    costs = [cost(result["model"], result["usage"])] + ([cost(judge, judged)] if judge else [])
    retrieved = {p["article_id"] for p in result["passages"]}
    cited = ID.findall(reply) + (result["cited"] if status != "escalated" else [])  # the agent often lists its sources without writing them in the text
    record = {
        "id": question_id, "time": time_utc, "setup": setup, "model": result["model"], "judge_model": judge,
        "history": history, "condensed": result["condensed"], "passages": result["passages"],
        "tool_calls": [{**c, "output": tool_output(c)} for c in result["tool_calls"]],
        "attempts": attempts, "status": status, "reply": reply,
        "sources": sorted({i.strip("[] ") for i in cited} & retrieved),
        "latency_s": round(time.perf_counter() - started, 2), "usage": {k: v + judged[k] for k, v in result["usage"].items()},
        "cost_usd": None if None in costs else round(sum(costs), 6),
        "error": error,
    }
    _log(record)
    return record


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("question", nargs="*")
    parser.add_argument("--setup", choices=SETUPS, default="C")
    args = parser.parse_args()
    r = run([{"role": "user", "content": " ".join(args.question) or "Order 9001 came without the garlic knots."}], setup=args.setup)
    for n, a in enumerate(r["attempts"], 1):
        if a["check"] and a["check"]["problems"]:
            print(f"draft {n} blocked: {a['draft']}")
            print("".join(f"  - {p}\n" for p in a["check"]["problems"]))
    print(f"{r['reply']}\n\n[{r['status']}] tools: {[c['name'] for c in r['tool_calls']]}  {r['latency_s']}s  ${r['cost_usd']}")
    if r["error"]:
        print("error:", r["error"])
