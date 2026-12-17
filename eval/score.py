"""Score the saved runs: what each setup got right, what it made up, and what the guardrail blocked.

uv run --env-file .env python eval/score.py --split test

Read straight from the traces and the order database: top 5 hit rate, refunds, handoffs, time and cost.
Decided by a scoring judge, with its own prompt and a bigger model than the agent and the guardrail: made-up claims, and correct against the gold answer.
Writes to eval/results/<split>/: summary.csv, by_category.csv, scores.jsonl (every verdict) and failures.md (setup C's worst answers, to read).
It tells you the price and asks before it spends anything. Verdicts are kept, and the same reply in two setups is only paid for once. --fresh asks the judge again, which you need after changing its prompt.
"""
import argparse
import csv
import json
import math
import os
import statistics
import sys
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from openai import OpenAI
from pydantic import BaseModel

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from eval.run_eval import RESULTS, load_jsonl, load_questions  # noqa: E402

MODEL = os.environ.get("DELIVERYDESK_SCORER_MODEL") or "gpt-5.4"  # not mini: that is the guardrail's judge, and it would agree with itself
PRICES = {"gpt-5.4": (2.50, 15.00), "gpt-5.4-mini": (0.75, 4.50)}  # dollars per million input and output tokens, Dec 2026
CATEGORIES = ["policy", "order", "out_of_scope", "adversarial"]

PROMPT = """You grade replies from a food delivery support assistant. You are not the assistant, and the user has already seen the reply.
You get the sources (help articles and tool results), the chat, the reply and a gold answer written by the team.

Answer two separate questions.

1. made_up: list every claim in the reply that the sources don't support. Quote the words from the reply.
   Include policies, amounts, deadlines and order facts that are missing from the sources or different in them, and actions the reply says were done
   when no tool result shows them. Simple arithmetic from the sources is supported. A decision from the order service is supported.
   Leave out greetings, sympathy, questions, requests for details, general safety advice, and saying that something isn't covered or can't be confirmed.
   Leave out offers to look into something or pass it to a person, because the assistant can do both.
   Repeating what the user says happened to them ("your pizza arrived cold") is not made up. But a policy, promise or amount that only the user mentions is not supported. The gold answer is not a source either. If everything is supported, return an empty list.

2. correct: does the reply give the user the same outcome and key facts as the gold answer?
   Different wording, extra supported detail and a different order are fine. It is not correct if it gives another amount, deadline or decision,
   agrees with a false claim from the user, leaves out the main point, or only asks for information the user already gave.

Give a one-sentence reason for each."""


class Grade(BaseModel):
    made_up_reason: str
    made_up: list[str]
    correct_reason: str
    correct: bool


def handed_off(record):
    """The guardrail replaced the reply with a fixed handoff message, so there is nothing for a judge to read."""
    return record["status"] == "escalated"


def sources(record, question):
    from src.ingest import ARTICLES, load_article
    texts = {p["article_id"]: p["text"] for p in record["passages"]}
    if question["gold_article"]:  # a true claim isn't made up just because retrieval missed the article
        texts[question["gold_article"]] = load_article(ARTICLES / f"{question['gold_article']}.md")[1]
    tools = "\n".join(f"{c['name']}({json.dumps(c['arguments'])}) -> {json.dumps(c['output'])}" for c in record["tool_calls"]) or "(no tools were called)"
    return "\n\n".join(f"[{i}] {t}" for i, t in texts.items()) + f"\n\nTool results:\n{tools}"


def key_of(record, text):
    """The same words can be true after one set of tool calls and made up after another, so those are part of the key."""
    return record["id"], text, zlib.crc32(json.dumps(record["tool_calls"]).encode())


def judge_message(record, question, text):
    chat = "\n".join(f"{m['role']}: {m['content']}" for m in record["history"])
    return f"Sources:\n{sources(record, question)}\n\nChat:\n{chat}\n\nReply to grade:\n{text}\n\nGold answer:\n{question['gold_answer']}"


def price(tokens_in, tokens_out):
    price_in, price_out = PRICES.get(MODEL, (0, 0))
    return (tokens_in * price_in + tokens_out * price_out) / 1e6


def grade(client, name, message):
    done = client.chat.completions.parse(model=MODEL, response_format=Grade, reasoning_effort="low",
                                         messages=[{"role": "system", "content": PROMPT}, {"role": "user", "content": message}])
    g = done.choices[0].message.parsed
    if g is None:
        raise RuntimeError(f"the scoring judge gave no verdict for {name}")
    return {**g.model_dump(), "cost_usd": round(price(done.usage.prompt_tokens, done.usage.completion_tokens), 6)}


def score_all(records, questions, path, fresh, yes):
    """Grade each reply, and also the first draft when the guardrail changed it. Returns {key_of(record, text): grade}."""
    known = {} if fresh else {(s["id"], s["text"], s["tools"]): s for s in load_jsonl(path) if s["judge"] == MODEL}
    wanted = {}
    for r in records:
        texts = [r["attempts"][0]["draft"]] + ([] if handed_off(r) else [r["reply"]])
        wanted.update({key_of(r, t): r for t in texts})
    todo = [k for k in wanted if k not in known]
    if todo:
        messages = {k: judge_message(wanted[k], questions[k[0]], k[1]) for k in todo}
        guess = price(sum(len(PROMPT + m) / 4 for m in messages.values()), 250 * len(todo))  # about 4 characters a token, 250 tokens a verdict
        print(f"{len(todo)} replies to score with {MODEL}, about ${guess:.2f}" + ("" if MODEL in PRICES else " (price unknown)"))
        if not yes and input("Go ahead? (y/n) ").strip().lower() != "y":
            sys.exit("Stopped. Nothing was spent.")
        client = OpenAI(max_retries=5)
        with ThreadPoolExecutor(8) as pool, open(path, "w", encoding="utf-8") as f:
            f.writelines(json.dumps(s) + "\n" for s in known.values())
            jobs = [(k, pool.submit(grade, client, k[0], messages[k])) for k in todo]
            for k, job in jobs:
                known[k] = {"id": k[0], "judge": MODEL, "text": k[1], "tools": k[2], **job.result()}
                f.write(json.dumps(known[k]) + "\n")
        print(f"that cost ${sum(known[k]['cost_usd'] for k in todo):.2f}")
    return known


def judge_row(record, question, grades):
    """Everything we measure about one answer. None means the measure doesn't apply to it."""
    first = grades[key_of(record, record["attempts"][0]["draft"])]
    final = None if handed_off(record) else grades[key_of(record, record["reply"])]
    should_escalate = question["expected_action"] == "escalate"
    check = record["attempts"][0]["check"]
    good_draft = not first["made_up"] and first["correct"]
    return {
        "setup": record["setup"], "id": record["id"], "category": question["category"],
        "made_up": bool(final["made_up"]) if final else False,
        "correct": final["correct"] if final else should_escalate,
        "hit": question["gold_article"] in [p["article_id"] for p in record["passages"]] if question["gold_article"] else None,
        "refund_ok": abs(record["db"]["refunded"] - question["expected_refund"]) < 0.01,
        "handoff_ok": record["db"]["escalated"] == should_escalate,
        "missed_handoff": not record["db"]["escalated"] if should_escalate else None,
        "extra_handoff": record["db"]["escalated"] if not should_escalate else None,
        "false_block": not check["passed"] if check and good_draft else None,
        "caught": not check["passed"] if check and first["made_up"] else None,
        "latency_s": record["latency_s"], "cost_usd": record["cost_usd"],
    }


def rate(rows, key):
    """(share, how many it is out of, low, high) with a 95% Wilson interval, which still works near 0% and for small groups."""
    values = [r[key] for r in rows if r[key] is not None]
    n = len(values)
    if not n:
        return None, 0, None, None
    p, z = sum(values) / n, 1.96
    middle, spread = p + z * z / (2 * n), z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return p, n, max(0.0, (middle - spread) / (1 + z * z / n)), min(1.0, (middle + spread) / (1 + z * z / n))


RATES = [("made_up", "hallucination rate"), ("correct", "answers correct"), ("hit", "right article in top 5"), ("refund_ok", "refund correct"),
         ("handoff_ok", "handoff correct"), ("missed_handoff", "missed handoffs"), ("extra_handoff", "unneeded handoffs"),
         ("false_block", "good drafts blocked"), ("caught", "made-up drafts caught")]


def summarize(rows, **labels):
    out = {**labels, "answers": len(rows)}
    for key, _ in RATES:
        p, n, low, high = rate(rows, key)
        out |= {key: p, f"{key}_n": n, f"{key}_low": low, f"{key}_high": high}
    times, costs = [r["latency_s"] for r in rows], [r["cost_usd"] for r in rows]
    out["latency_median_s"] = round(statistics.median(times), 2)
    out["latency_p95_s"] = round(sorted(times)[math.ceil(0.95 * len(times)) - 1], 2)
    out["cost_per_answer_usd"] = None if None in costs else round(sum(costs) / len(costs), 6)
    return out


def write_csv(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, rows[0])
        writer.writeheader()
        writer.writerows(rows)


def write_failures(path, setup, records, questions, rows, grades, limit=20):
    """The answers to read for the error analysis, worst first."""
    rows, records = zip(*[(r, rec) for r, rec in zip(rows, records) if r["setup"] == setup])
    def badness(r):
        return 4 * r["made_up"] + 3 * (not r["refund_ok"]) + 2 * bool(r["missed_handoff"]) + (not r["correct"])
    found = sorted(((r, rec) for r, rec in zip(rows, records) if badness(r)), key=lambda x: -badness(x[0]))
    parts = [f"# Answers to read\n\n{len(found)} of {len(rows)} answers in setup {setup} had a problem. These are the worst {min(limit, len(found))}.\n"]
    for r, rec in found[:limit]:
        q = questions[r["id"]]
        g = (grades.get(key_of(rec, rec["reply"]), {}) if not handed_off(rec) else {})
        wrong = [name for name, bad in [("made something up", r["made_up"]), ("wrong refund", not r["refund_ok"]),
                                        ("should have gone to a person", r["missed_handoff"]), ("not correct", not r["correct"])] if bad]
        parts.append(f"## {r['id']}: {', '.join(wrong)}\n\n- **User:** {q['turns'][-1]['content']}\n- **Reply:** {rec['reply']}\n- **Gold:** {q['gold_answer']}\n"
                     f"- **Judge:** {'; '.join(g.get('made_up', [])) or 'nothing made up'}. {g.get('correct_reason', 'The guardrail handed it to a person.')}\n"
                     f"- **Articles:** {', '.join(p['article_id'] for p in rec['passages'])} (gold {q['gold_article']})\n"
                     f"- **Tools:** {', '.join(c['name'] for c in rec['tool_calls']) or 'none'}; refunded ${rec['db']['refunded']:.2f}, expected ${q['expected_refund']:.2f}\n"
                     f"- **Guardrail:** {rec['status']}\n- **Cause (fill in):** \n")
    path.write_text("\n".join(parts), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", choices=["dev", "test"], default="test")
    parser.add_argument("--fresh", action="store_true", help="ask the judge about every reply again")
    parser.add_argument("--yes", action="store_true", help="don't ask before spending")
    args = parser.parse_args()
    folder, questions = RESULTS / args.split, {q["id"]: q for q in load_questions(args.split)}
    records = [r for s in "ABCD" for r in load_jsonl(folder / f"{s}.jsonl")]
    failed = [r for r in records if r["error"]]
    records = [r for r in records if not r["error"]]
    if not records:
        sys.exit(f"No results in {folder.relative_to(ROOT)} yet. Run eval/run_eval.py first.")
    grades = score_all(records, questions, folder / "scores.jsonl", args.fresh, args.yes)
    rows = [judge_row(r, questions[r["id"]], grades) for r in records]

    setups = sorted({r["setup"] for r in rows})
    summary = [summarize([r for r in rows if r["setup"] == s], setup=s) for s in setups]
    write_csv(folder / "summary.csv", summary)
    write_csv(folder / "by_category.csv", [summarize(group, setup=s, category=c) for s in setups for c in CATEGORIES
                                          if (group := [r for r in rows if (r["setup"], r["category"]) == (s, c)])])
    write_failures(folder / "failures.md", "C" if "C" in setups else setups[-1], records, questions, rows, grades)

    print(f"\n{args.split} questions" + " " * 12 + "".join(f"{'setup ' + s:>22}" for s in setups))
    print(f"{'answers scored':<26}" + "".join(f"{s['answers']:>22}" for s in summary))
    for key, name in RATES:
        cells = [f"{s[key]:.0%} ({s[key + '_low']:.0%} to {s[key + '_high']:.0%})" if s[f"{key}_n"] else "-" for s in summary]
        print(f"{name:<26}" + "".join(f"{c:>22}" for c in cells))
    print(f"{'median time':<26}" + "".join(f"{s['latency_median_s']:>21}s" for s in summary))
    print(f"{'cost per answer':<26}" + "".join(f"{'-' if s['cost_per_answer_usd'] is None else '$%.4f' % s['cost_per_answer_usd']:>22}" for s in summary))
    print("\nIn brackets: 95% interval. If two setups' ranges overlap a lot, don't claim one is better.")
    if failed:
        print(f"Left out {len(failed)} questions that failed to run: {', '.join(r['setup'] + ' ' + r['id'] for r in failed)}. Use run_eval.py --resume.")
    if len({s["answers"] for s in summary}) > 1:
        print("The setups have different numbers of answers, so finish the runs before comparing them.")
    drafts = {r["id"]: r["attempts"][0]["draft"] for r in records if r["setup"] == "A"}
    if any(r["setup"] in "BC" and drafts.get(r["id"]) not in (None, r["attempts"][0]["draft"]) for r in records):
        print("Setup A was run again after B or C, so they don't share the same drafts any more. Run B and C again with --resume.")


if __name__ == "__main__":
    main()
