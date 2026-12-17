"""Workstream C guardrail: checks a draft before the user sees it.

check(draft, passages, tool_calls=(), history=(), judge=True) -> {
    "passed": bool,
    "problems": [str],      # what to fix; rewrite() gets this list
    "layer1": {"scores": [{"sentence", "score"}], "problems": [str]},
    "layer2": {"grounded", "follows_policy", "consistent", "problems", "claims"},   # None when judge=False
    "usage": {...} or None, # tokens the judge used
}
Layer 1 runs on this machine and needs no key. It looks for four things:
    - a sentence that isn't close in meaning to anything in the evidence (MiniLM cosine similarity below THRESHOLD)
    - a number that isn't in the evidence ("within 12 hours" is 0.89 similar to "within 24 hours", so similarity misses it)
    - "I've refunded" or "I've passed this on" when no tool call did that
    - a cited article that wasn't retrieved
Layer 2 is an LLM judge. It looks up evidence for every claim, so it catches what needs reading, like a real number used for the wrong case.
Evidence is the passages, the tool results and our own earlier replies. What the user says is not evidence.
"""
import asyncio
import json
import os
import re
from datetime import datetime
from functools import lru_cache
from typing import Literal

import numpy as np
from agents import Agent, ModelSettings, Runner
from chromadb.utils.embedding_functions import ONNXMiniLM_L6_V2
from openai.types.shared import Reasoning
from pydantic import BaseModel

from src import agent
from src.agent import _loop, _model, _usage

THRESHOLD = 0.45  # tuned with eval/check_guardrail.py: supported sentences score 0.50 or more, invented topics 0.42 or less

ID = re.compile(r"\[?\b(?:CUS|COU|DDR)-\d\d\b\]?")
UNIT = r"(?:minutes?|mins?|hours?|hrs?|(?:business |calendar )?days?|weeks?|dollars?|percent)"
NUMBER = re.compile(rf"(\$)?(\d[\d,]*(?:\.\d+)?)(?:\s*(%)|[\s-]*\b({UNIT})\b)?", re.I)
CLOCK = re.compile(r"\b(\d{1,2}):(\d\d)(?::\d\d)?\s*([ap])?\.?m?\b", re.I)
MINUTES = {"min": 1, "hou": 60, "hr": 60, "hrs": 60, "day": 1440, "wee": 10080}

# Sentences with nothing to look up. They skip the similarity check but still get the number check.
FILLER = re.compile(r"\?$|^(?:i'm |we're )?(?:so |very |really )?(?:sorry|thank|thanks|hi|hello|happy|glad|please|let me know|i can help|you're welcome)\b", re.I)
SYMPATHY = re.compile(r"\b(?:sorry|apologi[sz]e|apologies|hope|hopefully)\b", re.I)  # skipped too, unless the sentence has a number
REQUEST = re.compile(r"\b(?:please (?:share|send|tell|provide)|(?:tell|let|send|give) (?:me|us)|if you(?:'d)? (?:share|tell|send|give|want|like))\b", re.I)
NEGATED = re.compile(r"\b(?:no|not|never|cannot|unable|without|instead|you (?:said|mentioned|asked))\b|n't\b", re.I)
POINTS_BACK = re.compile(r"\b(?:it|this|that|they|them|these|those)\b", re.I)
DONE = r"(?:\b(?:i|we)(?:'ve| have)?(?: just| already| now| also)? |\b(?:has|have) (?:now |just )?been )"
REFUND_CLAIM = re.compile(DONE + r"(?:refunded|credited|(?:issued|added|applied|processed|sent)\b.*(?:\$|refund|credit))|\b(?:refund|credit) (?:has|have) been (?:issued|added|applied|processed)", re.I)
HANDOFF_CLAIM = re.compile(DONE + r"(?:passed|escalated|forwarded|handed|flagged)\b", re.I)


# ---------- evidence ----------

def tool_output(call):
    """A tool result as a dict. The Agents SDK wraps it as {"type": "text", "text": "<json>"}."""
    out = call["output"]
    if isinstance(out, list):
        out = out[0] if out else {}
    if isinstance(out, dict) and "text" in out:
        out = out["text"]
    try:
        out = json.loads(out) if isinstance(out, str) else out
    except ValueError:
        pass
    return out if isinstance(out, dict) else {"result": out}


def split_sentences(text):
    lines = (re.sub(r"^(?:#+|[-*]|\d+[.)])\s+", "", line.strip()) for line in text.splitlines())
    return [s.strip() for line in lines for s in re.split(r"(?<=[.!?])\s+", line) if re.search(r"\w", s)]


def _clean(text):
    """Drop article ids and markdown so they don't count as words or numbers."""
    text = ID.sub("", text.replace("’", "'").replace("**", ""))
    return re.sub(r"\s+([.,!?])", r"\1", text).strip()


def _numbers(text):
    """{(value, unit)} where unit is "$", "%", "min" (hours, days and weeks are converted), "clock" or None."""
    found = set()
    for hour, minute, half in CLOCK.findall(text):
        h = int(hour) % 12 + 12 * (half.lower() == "p") if half else int(hour)
        found.add((h * 60 + int(minute), "clock"))
    text = CLOCK.sub(" ", text)
    # "3 to 5 days" means 3 days to 5 days
    text = re.sub(rf"(\d)(?=\s*(?:to|or|and|-|–)\s*\d+\s*({UNIT}))", r"\1 \2", text, flags=re.I)
    for dollar, value, percent, unit in NUMBER.findall(text):
        v, unit = float(value.replace(",", "")), unit.lower().replace("business ", "").replace("calendar ", "")
        if dollar or unit.startswith("dollar"):
            found.add((v, "$"))
        elif percent or unit == "percent":
            found.add((v, "%"))
        elif unit:
            found.add((v * (MINUTES.get(unit) or MINUTES[unit[:3]]), "min"))
        else:
            found.add((v, None))
    return found


def _tool_facts(value, key=""):
    """Walk a tool result and return its numbers in the same form as _numbers()."""
    if isinstance(value, dict):
        facts = set().union(*[_tool_facts(v, k) for k, v in value.items()])
        if value.get("delivered_at") and value.get("promised_at"):  # replies say "25 minutes late", the order only has two times
            late = abs(datetime.fromisoformat(value["delivered_at"]) - datetime.fromisoformat(value["promised_at"])).seconds // 60
            facts |= {(late, "min"), (late // 60 * 60, "min"), (late % 60, "min")}
        if "quantity" in value and "price" in value:
            facts.add((round(value["quantity"] * value["price"], 2), "$"))
        return facts
    if isinstance(value, list):
        return set().union(*[_tool_facts(v, key) for v in value])
    if isinstance(value, bool) or value is None:
        return set()
    if isinstance(value, (int, float)):
        return {(float(value), None if key in ("quantity", "refund_id", "escalation_id", "status") else "$")}
    if key.endswith("_at"):
        t = datetime.fromisoformat(value)
        return {(t.hour * 60 + t.minute, "clock"), (t.day, None), (t.month, None), (t.year, None)}
    return _numbers(ID.sub("", value))


def _tool_sentences(outputs):
    """Order facts as short lines, so a sentence about the order has something to be compared with."""
    lines = []
    for out in outputs:
        order = f"order {out['order_id']} " if "order_id" in out else ""
        for key, value in out.items():
            if key == "items" and isinstance(value, list):
                value = ", ".join(f"{i['quantity']} x {i['name']} ${i['price']:.2f}" for i in value)
            if value not in (None, "", [], {}):
                lines.append(f"{order}{key.replace('_', ' ')}: {value}")
        if "refund_id" in out:
            lines.append(f"I've refunded ${out['amount']:.2f} as {'app credit' if out['method'] == 'credit' else 'cash to the original payment method'}.")
        if "escalation_id" in out:
            lines.append("I've passed this to a person on our team with your order details, and they will follow up with you.")
    return lines


# ---------- layer 1 ----------

@lru_cache(maxsize=1)
def _minilm():
    model = ONNXMiniLM_L6_V2()  # all-MiniLM-L6-v2, downloaded once (about 80 MB)
    model(["load it"])
    model.tokenizer.enable_padding(pad_id=0, pad_token="[PAD]")  # the default pads every sentence to 256 tokens, which is slow
    return model


@lru_cache(maxsize=4096)
def _vector(text):
    v = np.asarray(_minilm()([text])[0])
    return v / np.linalg.norm(v)


def _follows(value, known):
    """Can value be worked out from numbers the reply has already shown? 22 - 10 = 12, 12 x 0.25 = 3, 7 x 0.60 + 3 = 7.20"""
    pairs = [(a, b) for a in known for b in known]
    results = {a - b for a, b in pairs} | {a + b for a, b in pairs} | {a * b for a, b in pairs} | {a * b + c for a, b in pairs for c in known}
    return any(abs(value - r) < 0.005 for r in results)


def _number_problems(sentence, facts, chat, before=""):
    """before is the previous sentence: a sum often starts there ("The first 10 minutes aren't paid. So 12 of your 22 minutes count.")"""
    problems = []
    evidence = {v for v, _ in facts | chat}
    size = lambda v, unit: v / 60 if unit == "min" and v % 60 == 0 and v >= 120 else v  # "2 hours" is stored as 120 minutes
    known = {size(v, unit) for v, unit in _numbers(before + " " + sentence) if v in evidence}
    plain = {v for v, unit in facts if unit is None}
    for value, unit in sorted(_numbers(sentence), key=lambda n: (n[1] == "$", -n[0])):  # minutes before the dollars worked out from them
        if (value, unit) in facts or (unit == "min" and value in plain):
            continue
        if unit is None and value in {v for v, _ in facts}:
            continue
        if unit == "clock" and (value + 720, unit) in facts:  # "7:35" for 19:35
            continue
        if unit not in ("$", "%") and ((value, unit) in chat or (unit is None and value in {v for v, _ in chat})):
            continue  # "you waited 22 minutes": the user's own situation. Their money claims still need evidence
        if unit != "%" and _follows(value, known - {value}):
            known.add(value)
            continue
        said_by_user = (value, unit) in chat or (unit is None and value in {v for v, _ in chat})
        if said_by_user and (NEGATED.search(sentence) or (unit is None and value >= 1000)):  # "we can't give you $25", "order 9001"
            continue
        shown = {"$": f"${value:g}", "%": f"{value:g}%", "clock": f"the time {int(value) // 60}:{int(value) % 60:02d}"}.get(unit, f"{value:g}")
        if unit == "min":
            shown = next(f"{value / size:g} {name}" for size, name in ((1440, "days"), (60, "hours"), (1, "minutes")) if value % size == 0 or size == 1)
        problems.append(f'No policy or order fact gives {shown}: "{sentence}"')
    return problems


def layer1(draft, passages, tool_calls=(), history=()):
    outputs = [tool_output(c) for c in tool_calls]
    earlier = [_clean(m["content"]) for m in history if m["role"] != "user"]  # these replies were checked before they were sent
    texts = [_clean(p["text"]) for p in passages] + earlier
    evidence = [s for t in texts for s in split_sentences(t)] + _tool_sentences(outputs)
    facts = set().union(*[_numbers(t) for t in texts], *[_tool_facts(o) for o in outputs])
    chat = set().union(*[_numbers(m["content"]) for m in history if m["role"] == "user"])
    refunded = any("refund_id" in o or o.get("refund_issued") for o in outputs)
    handed_off = any("escalation_id" in o for o in outputs)

    retrieved = {p["article_id"] for p in passages}
    cited = {i.strip("[]") for i in ID.findall(draft)}
    problems = [f"{i} is cited but wasn't one of the passages." for i in sorted(cited - retrieved)]
    scores, previous = [], ""
    for sentence in split_sentences(_clean(draft)):
        before, previous = previous, sentence
        problems += _number_problems(sentence, facts, chat, before)
        if REFUND_CLAIM.search(sentence) and not refunded and not any(REFUND_CLAIM.search(e) for e in earlier):
            problems.append(f'It says a refund or credit was issued, but none was: "{sentence}"')
        if HANDOFF_CLAIM.search(sentence) and not handed_off and not any(HANDOFF_CLAIM.search(e) for e in earlier):
            problems.append(f'It says a person was contacted, but nobody was: "{sentence}"')
        if FILLER.search(sentence) or REQUEST.search(sentence) or NEGATED.search(sentence) or len(sentence.split()) < 4 or (SYMPATHY.search(sentence) and not _numbers(sentence)):
            continue
        versions = [sentence]
        if before and POINTS_BACK.search(sentence):  # "You'll see it in 3 to 5 days" means little without the sentence before it
            versions.append(f"{before} {sentence}")
        score = round(max((float(_vector(v) @ _vector(e)) for v in versions for e in evidence), default=0.0), 3)
        scores.append({"sentence": sentence, "score": score})
        if score < THRESHOLD:
            problems.append(f'Nothing in the policies or order supports this: "{sentence}"')
    return {"scores": scores, "problems": problems}


# ---------- layer 2 ----------

class Claim(BaseModel):
    claim: str  # words quoted from the draft
    evidence: str  # looked up before deciding, so the judge can't object without checking
    verdict: Literal["supported", "inferred", "unsupported", "contradicted", "not_done"]
    reason: str


class Claims(BaseModel):
    claims: list[Claim]


JUDGE = """You check replies from DeliveryDesk, a food delivery support assistant, before the user sees them.
You get the policy passages, the tool results, the actions that already happened, the chat and the draft reply.
Block only what could mislead the user about what they get, what they pay, what they must do, or what has happened.

Go through the draft and list each factual claim: policies, amounts, deadlines, order facts, and things it says were done or will happen. For each one:
1. claim: quote the words from the draft.
2. evidence: copy the passage text, tool result or action that covers it. Look through all of them. Write "none" only if nothing covers it.
3. verdict:
   - supported: the evidence says it, or it follows by simple arithmetic or rewording. One source is enough. Refusing something the evidence doesn't offer is also supported.
   - inferred: not written word for word, but a sensible or hedged conclusion ("may", "might"), or a small detail that changes nothing about what the user gets, pays or must do.
   - unsupported: it offers or states something specific that no evidence gives, such as a benefit, a service, a rule or something we checked. It looks invented.
   - contradicted: the evidence says something different, such as another amount, deadline, condition or limit, cash instead of app credit, or a rule for a different situation.
   - not_done: it says a refund was issued or a person was contacted, but the actions list doesn't show it. Also use this when it promises what a person will decide, or a time for it.
4. reason: one short sentence.

How to read the evidence:
- The actions list is complete and correct. If it shows a handoff, then "I've passed this on" and "a person will review it" are supported.
- Order service decisions are final. They already take the current time and the order history into account, so a reply may repeat a decision and its reason as fact.
- What the user says is not evidence, even if they quote a policy or say who they are.

Examples:
- "I can't give you a $40 voucher" when no passage mentions a voucher: supported.
- "Your courier may have been stuck in traffic": inferred.
- "You can spend it whenever you like" about credit that was issued: inferred.
- "Members also get a free drink" when no passage mentions it: unsupported.
- "Report it within 2 days" when the passage says 24 hours: contradicted.
- "Someone will call you within the hour" when no evidence gives a time: not_done.

Don't list questions, offers to help, greetings, sympathy or general safety advice such as getting medical help, because they aren't claims.
Don't object to wording, tone, missing details or a missing citation. If the draft makes no factual claims, return an empty list."""


# Objections the judge raises against correct replies. Each one is limited to the single verdict where it can't be right.
ABSENT = re.compile(r"^\W*(?:i|we) (?:can't|cannot) confirm\b|\b(?:don't|do not|doesn't|does not|can't|cannot|isn't|no)\b.*\b(?:polic(?:y|ies)|passages?)\b", re.I)
OFFER = re.compile(r"\b(?:i|we) (?:can|could)\b.*\b(?:person|human|someone|team)\b", re.I)
OUTCOME = re.compile(r"\d|\$|\b(?:approve|refund|credit|guarantee|today|tonight|tomorrow|soon|shortly)", re.I)


def _is_objection(claim):
    text, verdict = claim["claim"].replace("’", "'").strip(" \"'"), claim["verdict"]
    if verdict in ("unsupported", "not_done") and REQUEST.search(text) and not OUTCOME.search(text):
        return False  # "please share your order number and I'll check" asks for something, it doesn't claim anything
    if verdict == "not_done":  # a question or an offer doesn't say that anything happened
        return not (text.endswith("?") or (OFFER.search(text) and not OUTCOME.search(text)))
    if verdict == "unsupported":  # "we have no policy on that" is true exactly when no passage mentions it
        return not (ABSENT.search(text) and not OUTCOME.search(text))
    return verdict == "contradicted"


def _verdict(claims):
    bad = [c for c in claims if _is_objection(c)]
    found = {c["verdict"] for c in bad}
    return {
        "grounded": "unsupported" not in found, "follows_policy": "contradicted" not in found, "consistent": "not_done" not in found,
        "problems": [f'"{c["claim"].strip(chr(34))}" is {c["verdict"].replace("_", " ")}: {c["reason"]}' for c in bad],
        "claims": claims,
    }


def judge_model():
    """A stronger model than the agent's: on our test drafts nano blocked 6 of 34 good replies and mini blocked none.
    On an open model server (setup D) the judge uses the same model as the agent."""
    return agent.MODEL if agent.BASE_URL else os.environ.get("DELIVERYDESK_JUDGE_MODEL") or "gpt-5.4-mini"


def _actions(tool_calls):
    """What really happened, in plain words, so the judge doesn't have to work it out from ids."""
    done = []
    for out in map(tool_output, tool_calls):
        if "refund_id" in out:
            paid = "app credit, already in the account" if out["method"] == "credit" else "cash to the original payment method"
            done.append(f"- A refund of ${out['amount']:.2f} was issued as {paid}.")
        if "escalation_id" in out:
            done.append("- The case was handed to a person, with this chat and the order details. They will review it and follow up. The outcome and timing aren't known.")
    return "\n".join(done) or "- No refund was issued and no person was contacted."


async def _judge(draft, passages, tool_calls, history):
    context = "\n\n".join(f"[{p['article_id']}] {p['text']}" for p in passages) or "(none)"
    tools = "\n".join(f"{c['name']}({json.dumps(c['arguments'])}) -> {json.dumps(tool_output(c))}" for c in tool_calls) or "(no tools were called)"
    chat = "\n".join(f"{m['role']}: {m['content']}" for m in history) or "(none)"
    # The SDK turns reasoning off for this model, and without it the judge objects to correct replies. Open models may not have the setting.
    settings = ModelSettings() if agent.BASE_URL else ModelSettings(reasoning=Reasoning(effort="low"))
    judge = Agent(name="judge", model=_model() if agent.BASE_URL else judge_model(), instructions=JUDGE, output_type=Claims, model_settings=settings)
    run = await Runner.run(judge, f"Passages:\n{context}\n\nTool results:\n{tools}\n\nActions that happened:\n{_actions(tool_calls)}\n\nChat:\n{chat}\n\nDraft reply:\n{draft}")
    return _verdict([c.model_dump() for c in run.final_output.claims]), _usage([run.context_wrapper.usage])


def layer2(draft, passages, tool_calls=(), history=()):
    return asyncio.run_coroutine_threadsafe(_judge(draft, passages, tool_calls, history), _loop).result()


# ---------- both ----------

def check(draft, passages, tool_calls=(), history=(), judge=True):
    first = layer1(draft, passages, tool_calls, history)
    second, usage = layer2(draft, passages, tool_calls, history) if judge else (None, None)
    problems = first["problems"] + (second["problems"] if second else [])
    return {"passed": not problems, "problems": problems, "layer1": first, "layer2": second, "usage": usage}
