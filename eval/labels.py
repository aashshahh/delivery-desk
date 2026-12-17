"""Check the scoring judge against people: 40 answers, each labelled by two of us, 20 per person.

uv run python eval/labels.py make     # after scoring: writes eval/labels/<name>.csv, one sheet per person
uv run python eval/labels.py score    # after everyone has filled in theirs

In your sheet, put yes or no in the last two columns. Work alone, without showing the others your answers: the point is to see whether
two people agree by themselves. The sheets don't say which setup an answer came from or what the judge decided.
"""
import csv
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from eval.run_eval import RESULTS, load_jsonl, load_questions  # noqa: E402
from eval.score import CATEGORIES, handed_off, key_of, write_csv  # noqa: E402

PEOPLE = ["apurva", "eden", "aash", "sanat"]
PAIRS = [(0, 1), (2, 3), (0, 2), (1, 3), (0, 3), (1, 2)]  # everyone is paired with everyone
SHEETS, KEY = ROOT / "eval" / "labels", RESULTS / "test" / "labels_key.json"
ASK = {"made_up": "does it say anything the sources don't support? (yes/no)", "correct": "same outcome and key facts as the gold answer? (yes/no)"}


def readable_tools(record):
    return "\n".join(f"{c['name']}: " + ", ".join(f"{k}={v}" for k, v in c["output"].items() if v not in (None, [], "")) for c in record["tool_calls"]) or "none"


def make():
    if SHEETS.exists() and any(SHEETS.glob("*.csv")):
        sys.exit("eval/labels already has sheets. Move them away first, so nobody's labels are lost.")
    questions, rng = {q["id"]: q for q in load_questions("test")}, random.Random(524)
    chosen = []
    for setup in "AC":  # 20 from each, 5 per question type. Handoffs are skipped, because the judge doesn't read those.
        records = [r for r in load_jsonl(RESULTS / "test" / f"{setup}.jsonl") if not r["error"] and not handed_off(r)]
        for category in CATEGORIES:
            group = [r for r in records if questions[r["id"]]["category"] == category]
            if len(group) < 5:
                sys.exit(f"Setup {setup} has only {len(group)} finished {category} answers. Run more test questions in setups A and C first.")
            chosen += rng.sample(group, 5)
    rng.shuffle(chosen)
    sheets, key = {p: [] for p in PEOPLE}, {}
    for n, r in enumerate(chosen):
        q, answer_id = questions[r["id"]], f"L{n + 1:02d}"
        key[answer_id] = {"setup": r["setup"], "id": r["id"], "grade": key_of(r, r["reply"])}
        row = {"answer": answer_id, "chat": "\n".join(f"{m['role']}: {m['content']}" for m in q["turns"]), "reply": r["reply"], "gold answer": q["gold_answer"],
               "what the tools said": readable_tools(r), "articles it was given": "\n\n".join(f"[{p['article_id']}] {p['text']}" for p in r["passages"]),
               **{question: "" for question in ASK.values()}}
        for person in PAIRS[n % len(PAIRS)]:
            sheets[PEOPLE[person]].append(row)
    SHEETS.mkdir(exist_ok=True)
    KEY.write_text(json.dumps(key, indent=1), encoding="utf-8")
    for person, rows in sheets.items():
        write_csv(SHEETS / f"{person}.csv", rows)
        print(f"eval/labels/{person}.csv: {len(rows)} answers")


def agreement(pairs):
    """Percent agreement and Cohen's kappa, which takes out the agreement you would get by chance."""
    n = len(pairs)
    same = sum(a == b for a, b in pairs) / n
    yes_a, yes_b = sum(a for a, _ in pairs) / n, sum(b for _, b in pairs) / n
    chance = yes_a * yes_b + (1 - yes_a) * (1 - yes_b)
    return same, None if chance == 1 else (same - chance) / (1 - chance)


def score():
    key, labels = json.loads(KEY.read_text(encoding="utf-8")), {}
    for person in PEOPLE:
        with open(SHEETS / f"{person}.csv", newline="", encoding="utf-8-sig") as f:  # Excel adds a hidden mark at the start
            for row in csv.DictReader(f):
                given = {name: row[question].strip().lower() for name, question in ASK.items()}
                if not set(given.values()) <= {"yes", "no"}:
                    sys.exit(f"{person}.csv, answer {row['answer']}: both of the last two columns need yes or no.")
                labels.setdefault(row["answer"], {})[person] = {name: value == "yes" for name, value in given.items()}
    judged = {(s["id"], s["text"], s["tools"]): s for s in load_jsonl(RESULTS / "test" / "scores.jsonl")}
    merged = []
    for answer_id, k in key.items():
        grade = judged[tuple(k["grade"])]
        (p1, l1), (p2, l2) = labels[answer_id].items()
        merged.append({"answer": answer_id, "setup": k["setup"], "id": k["id"], "person_1": p1, "person_2": p2,
                       **{f"{name}_{n}": l[name] for name in ASK for n, l in ((1, l1), (2, l2))},
                       "made_up_judge": bool(grade["made_up"]), "correct_judge": grade["correct"]})
    write_csv(ROOT / "eval" / "human_labels.csv", merged)
    for name, title in (("made_up", "made something up"), ("correct", "correct")):
        people = [(m[f"{name}_1"], m[f"{name}_2"]) for m in merged]
        judge = [(m[f"{name}_{n}"], m[f"{name}_judge"]) for m in merged for n in (1, 2)]
        for who, pairs in (("two people", people), ("person and judge", judge)):
            same, kappa = agreement(pairs)
            print(f"{title:<18} {who:<17} agree {same:.0%}   kappa {'not defined, everyone gave the same label' if kappa is None else f'{kappa:.2f}'}")
    print("Saved to eval/human_labels.csv. If the judge agrees with people much less than people agree with each other, "
          "use the human labels for the main comparison and say so.")


if __name__ == "__main__":
    {"make": make, "score": score}.get(sys.argv[1] if len(sys.argv) == 2 else "", lambda: sys.exit(__doc__))()
