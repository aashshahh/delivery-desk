"""Workstream B agent: condense the chat, retrieve passages, answer (calling tools through the MCP server).

answer(history) -> {
    "draft": str,                 # reply text
    "cited": [article ids],       # ids of the passages it relied on
    "passages": [...],            # what retrieve() returned: {"article_id", "text", "score"}
    "condensed": {question, role, issue_type, order_id},
    "tool_calls": [{"name", "arguments", "output"}],
    "usage": {requests, input_tokens, output_tokens, total_tokens},   # all model calls for this answer
    "model": str,
}
history is a list of {"role": "user" | "assistant", "content": str}, last item from the user.
Chats longer than 8 messages are summarized first (older turns replaced by one summary message).
Set DELIVERYDESK_BASE_URL (and DELIVERYDESK_MODEL) to point at an OpenAI-compatible server such as Ollama.
"""
import asyncio
import json
import os
import sys
from pathlib import Path

from agents import Agent, OpenAIChatCompletionsModel, Runner, set_tracing_disabled
from agents.mcp import MCPServerStdio
from openai import AsyncOpenAI
from pydantic import BaseModel

from src.retrieval import retrieve

MODEL = os.environ.get("DELIVERYDESK_MODEL", "gpt-5.4-nano")
BASE_URL = os.environ.get("DELIVERYDESK_BASE_URL")  # e.g. http://localhost:11434/v1 for Ollama (setup D)
MAX_MESSAGES, KEEP_RECENT = 8, 4  # summarize the chat once it passes 8 messages, keeping the last 4


def _model():
    if not BASE_URL:
        return MODEL
    set_tracing_disabled(True)  # tracing uploads to OpenAI, which a local model has no key for
    client = AsyncOpenAI(base_url=BASE_URL, api_key=os.environ.get("DELIVERYDESK_API_KEY", "ollama"))
    return OpenAIChatCompletionsModel(model=MODEL, openai_client=client)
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
- Order facts must come from tools. Call lookup_order before talking about an order. Never guess an order id. Times from tools use a 24-hour clock, so 07:00 is morning.
- When a customer reports a problem with a specific order, or asks what they get for it, call check_refund_eligibility before naming any amount, even if a passage gives the rule. Never work out the amount yourself.
- Only call issue_refund if the decision is "approve", and call it before you reply, so you never promise a refund you didn't issue. If the method is customer_choice, ask the customer cash or credit first and refund once they answer.
- If the decision is "escalate", or the issue is food safety, a courier accident, a duplicate charge, or you are unsure, call escalate_to_human with a short summary and tell the user a person will pick it up.
- If the decision is "deny", explain why in plain words with the rule's numbers.
- Cite only ids of the passages you were given, in square brackets like [CUS-01], and list them in cited_passage_ids. Never cite rule ids (DDR-xx) or invent ids; if there are no passages, cite nothing.
- Keep replies short and kind. Customers and couriers only see policies for their own role.

Examples of the tone, citing and when to escalate:
"""


def _instructions():
    shots = "\n\n".join(
        f"Situation: {s['situation']}\nUser: {s['customer']}\nTools: {s['tools']}\nReply: {s['reply']}\nThen: {s['after']}"
        for s in FEWSHOT
    )
    return INSTRUCTIONS + shots


async def _summarize(history):
    """Memory: once the chat is long, replace the older turns with a short summary and keep the last few verbatim."""
    if len(history) <= MAX_MESSAGES:
        return history, None
    old, recent = history[:-KEEP_RECENT], history[-KEEP_RECENT:]
    summarizer = Agent(
        name="summarizer", model=MODEL,
        instructions="Summarize this support chat in under 100 words. Keep order ids, amounts, refund decisions, "
                     "what the user still wants and whether they are a customer or courier.",
    )
    result = await Runner.run(summarizer, "\n".join(f"{m['role']}: {m['content']}" for m in old))
    summary = {"role": "system", "content": f"Summary of the earlier conversation: {result.final_output}"}
    return [summary] + recent, result.context_wrapper.usage


def _tool_calls(items):
    outputs = {}
    for it in items:
        if it.type == "tool_call_output_item":
            raw = it.raw_item
            outputs[raw["call_id"] if isinstance(raw, dict) else raw.call_id] = it.output
    calls = []
    for it in items:
        if it.type == "tool_call_item":
            args = it.raw_item.arguments
            calls.append({"name": it.raw_item.name, "arguments": json.loads(args) if args else {},
                          "output": outputs.get(it.raw_item.call_id)})
    return calls


async def _answer(history):
    usages = []
    history, used = await _summarize(history)
    if used:
        usages.append(used)

    condenser = Agent(
        name="condenser", model=_model(), output_type=Condensed,
        instructions="Rewrite the user's latest message as a standalone question using the chat history. "
                     "Extract the user's role (customer or courier), an issue label and the order id if one was mentioned.",
    )
    transcript = "\n".join(f"{m['role']}: {m['content']}" for m in history)
    cond_run = await Runner.run(condenser, transcript)
    condensed = cond_run.final_output
    usages.append(cond_run.context_wrapper.usage)

    passages = retrieve(condensed.question, k=5, audience=condensed.role if condensed.role in ("customer", "courier") else None)
    context = "\n\n".join(f"[{p['article_id']}] {p['text']}" for p in passages) or "(no passages found)"
    messages = history[:-1] + [{
        "role": "user",
        "content": f"Passages:\n{context}\n\nUser role: {condensed.role}\nOrder id: {condensed.order_id}\n\nUser message: {history[-1]['content']}",
    }]

    params = {"command": sys.executable, "args": ["-m", "src.mcp_server"]}
    async with MCPServerStdio(params=params, client_session_timeout_seconds=30) as server:
        agent = Agent(name="deliverydesk", model=_model(), instructions=_instructions(), mcp_servers=[server], output_type=Draft)
        run = await Runner.run(agent, messages)
    usages.append(run.context_wrapper.usage)
    draft = run.final_output
    return {
        "draft": draft.answer, "cited": draft.cited_passage_ids, "passages": passages, "condensed": condensed.model_dump(),
        "tool_calls": _tool_calls(run.new_items), "model": MODEL,
        "usage": {k: sum(getattr(u, k) for u in usages) for k in ("requests", "input_tokens", "output_tokens", "total_tokens")},
    }


_loop = asyncio.new_event_loop()  # one loop for every call: the OpenAI client caches connections to the loop that made them


def answer(history):
    return _loop.run_until_complete(_answer(history))


if __name__ == "__main__":
    print(json.dumps(answer([{"role": "user", "content": " ".join(sys.argv[1:]) or "Order 9001 came without the garlic knots."}]), indent=2))
