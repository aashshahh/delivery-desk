"""Draws how the assistant got to a reply, as stops on a delivery route: read it, find the policy, look up the order, check the draft, send it.

Everything comes from the record src/pipeline.py returns, or from what app/live.py knows so far.
Text from the model or the user is always escaped before it goes into the page.
"""
import re
from html import escape

ARTICLE = re.compile(r"\b(?:CUS|COU)-\d\d\b")
IDS = re.compile(r"\s*\[(?:CUS|COU)-\d\d(?:[,;]\s*(?:CUS|COU)-\d\d)*\]")
QUOTES = " \t\n\"'“”‘’"


def without_ids(text):
    """The sources are listed under the reply, so the [CUS-01] marks inside it are noise."""
    return IDS.sub("", text)


def plain(text):
    """Drop the markdown stars and article marks, for places that show text as it is."""
    return without_ids(text).replace("**", "").strip()


def order_of(record):
    """The order a reply was about, without the # some people write."""
    return (record["condensed"].get("order_id") or "").strip().lstrip("#") or None


def objections(attempt):
    """(the words that failed, why) for each problem the guardrail found in this draft."""
    check, found = attempt["check"], []
    claims = check["layer2"]["claims"] if check["layer2"] else []
    for problem in check["layer1"]["problems"]:  # these end with the sentence: No policy gives $25: "You get $25."
        why, _, words = problem.partition(': "')
        found.append((words.rstrip('"'), why.rstrip(".") + "."))
    for problem in check["layer2"]["problems"] if check["layer2"] else []:  # these start with the claim
        claim = next((c for c in claims if problem.lstrip(QUOTES).startswith(c["claim"].strip(QUOTES))), None)
        found.append((claim["claim"].strip(QUOTES), claim["reason"]) if claim else ("", problem))
    return found


def highlighted(draft, phrases):
    """The draft as HTML with the failed words marked, when they can be found in it."""
    text, spans = plain(draft), []
    for phrase in sorted(map(plain, phrases), key=len, reverse=True):
        at = text.find(phrase) if phrase else -1
        if at >= 0 and all(at >= end or at + len(phrase) <= start for start, end in spans):
            spans.append((at, at + len(phrase)))
    html, last = "", 0
    for start, end in sorted(spans):
        html += escape(text[last:start]) + f"<mark>{escape(text[start:end])}</mark>"
        last = end
    return (html + escape(text[last:])).replace("\n\n", "</p><p>").replace("\n", "<br>")


def based_on(evidence, words):
    """Where a claim was found, in two or three words."""
    tools = [words["evidence"][name] for name in ("issue_refund", "escalate_to_human", "check_refund_eligibility", "lookup_order") if name in evidence]
    articles = [f"{words['evidence']['article']} {i}" for i in dict.fromkeys(ARTICLE.findall(evidence))]
    return ", ".join((tools + articles)[:2])


def stop(title, body="", kind="done"):
    return f'<li class="stop {kind}"><h3>{escape(title)}</h3>{body}</li>'


def chips(items):
    return '<p class="chips">' + "".join(f"<span>{escape(i)}</span>" for i in items if i) + "</p>"


def understood(condensed, words):
    if not condensed.get("question"):
        return None
    order = (condensed.get("order_id") or "").lstrip("#")
    issue = (condensed.get("issue_type") or "").replace("_", " ")
    return f'<p>“{escape(condensed["question"])}”</p>' + chips([condensed.get("role"), issue, f"{words['order']} {order}" if order else ""])


def policies(passages, titles, words):
    """The articles that search found. The longer the bar, the closer the match."""
    rows = "".join(f'<li><span>{escape(titles.get(p["article_id"], p["article_id"]))}</span><i style="width:{max(4, min(100, p["score"] * 100)):.0f}%"></i></li>' for p in passages[:5])
    return f'<ul class="found">{rows}</ul>' if rows else f"<p>{escape(words['nothing_found'])}</p>"


def actions(calls, chat):
    words, rows = chat["thinking"], ""
    for call in calls:
        out = call["output"]
        label, detail, amount = chat["tools"].get(call["name"], call["name"]), "", ""
        if "error" in out:
            detail = words["failed"]
        elif call["name"] == "lookup_order":
            detail = f"{out.get('restaurant', '')}, {str(out.get('status', '')).replace('_', ' ')}"
        elif call["name"] == "check_refund_eligibility":
            detail = f"{words['decisions'].get(out.get('decision'), out.get('decision', ''))}. {out.get('reason', '')}"
            detail = detail.replace("Approved. Eligible.", words["decisions"]["approve"] + ".")
            amount = f"${out['amount']:.2f}" if out.get("amount") else ""
        elif "refund_id" in out:
            detail = words["paid"][out["method"]] if out.get("method") in words["paid"] else ""
            amount = f"${out['amount']:.2f}"
        rows += f'<li><b>{escape(label)}</b><em>{amount}</em><span>{escape(detail.strip())}</span></li>'
    return f'<ul class="did">{rows}</ul>' if rows else f"<p>{escape(words['no_order'])}</p>"


def held_back(attempt, words):
    found = objections(attempt)
    why = "".join(f"<li>{escape(reason)}</li>" for reason in dict.fromkeys(reason for _, reason in found))
    return f'<div class="slip"><p>{highlighted(attempt["draft"], [w for w, _ in found])}</p></div><p class="label">{escape(words["why"])}</p><ul class="why">{why}</ul>'


def supported(attempt, words):
    check = attempt["check"]
    if check["layer2"]:
        rows = [(plain(c["claim"]).strip(QUOTES), based_on(c["evidence"], words)) for c in check["layer2"]["claims"] if c["verdict"] == "supported"]
    else:
        rows = [(plain(s["sentence"]), f"{max(0, s['score']):.0%} {words['match']}") for s in check["layer1"]["scores"]]
    if not rows:
        return f"<p>{escape(words['no_claims'])}</p>"
    return '<ul class="claims">' + "".join(f"<li>{escape(text)}<span>{escape(source)}</span></li>" for text, source in rows) + "</ul>"


def stops(known, chat, titles):
    """Every stop we know about so far, in the order it happened."""
    words, names, route = chat["thinking"], chat["thinking"]["stops"], []
    read = understood(known["condensed"], words)
    if read:
        route.append(stop(names["read"], read))
    if known["passages"]:
        route.append(stop(names["found"], policies(known["passages"], titles, words)))
    if known["tool_calls"] is not None:
        route.append(stop(names["order"], actions(known["tool_calls"], chat)))
    for n, attempt in enumerate(known["attempts"]):
        if not attempt["check"]:
            route.append(stop(names["unchecked"], f"<p>{escape(chat['badges']['unchecked']['text'])}</p>", "skipped"))
        elif attempt["check"]["passed"]:
            route.append(stop(names["passed_again" if n else "passed"], supported(attempt, words)))
        else:
            route.append(stop(names["held_again" if n else "held"], held_back(attempt, words), "held"))
    return route


def wrap(route, fresh):
    """fresh: the last stop is new, so it slides in. Everything above it was already on the screen."""
    if fresh and route:
        route[-1] = route[-1].replace('class="stop ', 'class="stop new ', 1)
    return f'<ol class="route">{"".join(route)}</ol>'


def progress(known, chat, titles):
    """The route while the assistant is still working, ending at what it is doing now."""
    now = known["now"]
    if now in ("answered", "checked"):  # a draft that just failed gets rewritten next
        now = "rewriting" if len(known["attempts"]) == 1 and not known["attempts"][0]["check"]["passed"] else "checking"
    return wrap(stops(known, chat, titles), fresh=True) + f'<ol class="route now"><li class="stop now"><h3>{escape(chat["thinking"]["now"][now])}</h3></li></ol>'


def draw(record, chat, titles, fresh=False):
    """The whole route for a finished reply."""
    words, badge = chat["thinking"], chat["badges"][record["status"]]
    facts = [f"{record['latency_s']:.1f} {words['seconds']}"] + ([] if record["cost_usd"] is None else [f"${record['cost_usd']:.4f}"])
    end = f"<p>{escape(chat['errors']['check_failed'] if record['error'] else badge['text'])}</p>" + chips(facts)
    return wrap(stops(record, chat, titles) + [stop(badge["label"], end, "person" if record["status"] == "escalated" else "end")], fresh)
