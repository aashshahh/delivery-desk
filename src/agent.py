"""Workstream B agent: condense the chat, retrieve passages, answer (calling tools through the MCP server).

answer(history) -> {"draft": str, "cited": [article ids], "passages": [...], "condensed": {...}}
history is a list of {"role": "user" | "assistant", "content": str}, last item from the user.
"""
import asyncio
import json
import sys
from pathlib import Path

from agents import Agent, Runner
from agents.mcp import MCPServerStdio
from pydantic import BaseModel

from src.interfaces import retrieve  # swap for `from src.retrieval import retrieve` when Apurva's lands

MODEL = __import__("os").environ.get("DELIVERYDESK_MODEL", "gpt-5.4-nano")
FEWSHOT = json.loads((Path(__file__).resolve().parent.parent / "data" / "fewshot.json").read_text())


class Condensed(BaseModel):
    question: str  # standalone version of the user's latest message
    role: str  # "customer" or "courier"
    issue_type: str  # short label, e.g. missing_items, late, pay, other
    order_id: str | None


class Draft(BaseModel):
    answer: str
    cited_passage_ids: list[str]


INSTRUCTIONS = """You are DeliveryDesk, a support assistant for a food delivery app, talking to a customer or a courier.

Rules:
- Policy facts (windows, amounts, who gets what) must come only from the numbered passages you are given. If no passage supports a claim, say you can't confirm it. Never invent a policy, amount or promise.
- Order facts must come from tools. Call lookup_order before talking about an order. Never guess an order id.
- Before refunding, call check_refund_eligibility. Only call issue_refund if the decision is "approve". If the method is customer_choice, ask the customer cash or credit first.
- If the decision is "escalate", or the issue is food safety, a courier accident, a duplicate charge, or you are unsure, call escalate_to_human with a short summary and tell the user a person will pick it up.
- If the decision is "deny", explain why in plain words with the rule's numbers.
- Cite the passage ids you relied on in square brackets, like [CUS-01], and list them in cited_passage_ids.
- Keep replies short and kind. Customers and couriers only see policies for their own role.

Examples of the tone, citing and when to escalate:
"""


def _instructions():
    shots = "\n\n".join(
        f"Situation: {s['situation']}\nUser: {s['customer']}\nTools: {s['tools']}\nReply: {s['reply']}\nThen: {s['after']}"
        for s in FEWSHOT
    )
    return INSTRUCTIONS + shots


async def _answer(history):
    condenser = Agent(
        name="condenser", model=MODEL, output_type=Condensed,
        instructions="Rewrite the user's latest message as a standalone question using the chat history. "
                     "Extract the user's role (customer or courier), an issue label and the order id if one was mentioned.",
    )
    transcript = "\n".join(f"{m['role']}: {m['content']}" for m in history)
    condensed = (await Runner.run(condenser, transcript)).final_output

    passages = retrieve(condensed.question, k=5, audience=condensed.role if condensed.role in ("customer", "courier") else None)
    context = "\n\n".join(f"[{p['article_id']}] {p['text']}" for p in passages) or "(no passages found)"
    messages = history[:-1] + [{
        "role": "user",
        "content": f"Passages:\n{context}\n\nUser role: {condensed.role}\nOrder id: {condensed.order_id}\n\nUser message: {history[-1]['content']}",
    }]

    params = {"command": sys.executable, "args": ["-m", "src.mcp_server"]}
    async with MCPServerStdio(params=params, client_session_timeout_seconds=30) as server:
        agent = Agent(name="deliverydesk", model=MODEL, instructions=_instructions(), mcp_servers=[server], output_type=Draft)
        draft = (await Runner.run(agent, messages)).final_output
    return {"draft": draft.answer, "cited": draft.cited_passage_ids, "passages": passages, "condensed": condensed.model_dump()}


def answer(history):
    return asyncio.run(_answer(history))


if __name__ == "__main__":
    print(json.dumps(answer([{"role": "user", "content": " ".join(sys.argv[1:]) or "Order 9001 came without the garlic knots."}]), indent=2))
