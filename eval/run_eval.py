"""Run the evaluation questions through the whole pipeline in one setup and save a trace for each.

uv run --env-file .env python eval/run_eval.py --setup A --split dev --limit 5     # quick try
uv run --env-file .env python eval/run_eval.py --setup A                           # all 120 test questions, then B, then C

Run A first. B and C check the drafts that A saved instead of asking the agent again. That costs less, and it's a fairer comparison:
every setup sees the same drafts, so any difference comes from the guardrail and not from the agent answering differently the second time.

Writes eval/results/<split>/<setup>.jsonl: the trace from src/pipeline.py plus "db", what really changed in the order database.
It starts its own order service, and every question gets a fresh copy of the database, so one refund can't change the next answer.
If some questions fail or you stop it, run it again with --resume. Use --fresh to start over.
"""
import argparse
import json
import multiprocessing as mp
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scripts.make_orders import build  # noqa: E402

RESULTS = ROOT / "eval" / "results"
_mine = {}  # this worker's own database and order service


def load_questions(split):
    lines = (ROOT / "eval" / "questions.jsonl").read_text(encoding="utf-8").splitlines()
    return [q for q in map(json.loads, lines) if q["split"] == split]


def load_jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def pick(questions, limit):
    """An evenly spaced sample. The file is sorted by question type, so every type keeps its share."""
    if not limit or limit >= len(questions):
        return questions
    return [questions[n * len(questions) // limit] for n in range(limit)]


def unused(questions):
    """Leave out the questions from round 1. We read those answers to find what to fix, so they can't test the fixes."""
    used = {r["id"] for r in load_jsonl(RESULTS / "round1" / "A.jsonl")}
    return [q for q in questions if q["id"] not in used]


def saved_answer(a):
    """Turn a setup A trace back into what agent.answer() returned."""
    return {"draft": a["attempts"][0]["draft"], "cited": a["sources"], **{k: a[k] for k in ("passages", "condensed", "tool_calls", "usage", "model")}}


def start_worker(folder, port):
    """Start one order service on its own database."""
    folder.mkdir()
    build(folder / "clean.db")
    shutil.copyfile(folder / "clean.db", folder / "orders.db")
    server = subprocess.Popen([sys.executable, "-m", "uvicorn", "src.order_api:app", "--port", str(port), "--log-level", "warning"],
                              cwd=ROOT, env={**os.environ, "DELIVERYDESK_DB": str(folder / "orders.db")})
    for _ in range(100):
        try:
            httpx.get(f"http://127.0.0.1:{port}/openapi.json", trust_env=False)
            return server
        except httpx.HTTPError:
            time.sleep(0.2)
    server.terminate()
    raise RuntimeError("the order service did not start")


def _init(queue):
    folder, port = queue.get()
    sys.stderr = open(folder / "log.txt", "w")  # the tool server logs every request there, which would bury the progress lines
    _mine["folder"] = folder
    os.environ["ORDER_API_URL"] = f"http://127.0.0.1:{port}"
    os.environ["DELIVERYDESK_TRACES"] = str(folder)  # the pipeline's own log; we save the record it returns instead


def _changes(db):
    conn = sqlite3.connect(db)
    refunded = conn.execute("SELECT COALESCE(SUM(amount), 0) FROM refunds WHERE id > 3").fetchone()[0]  # 3 are there from the start
    escalated = conn.execute("SELECT COUNT(*) FROM escalations").fetchone()[0] > 0
    conn.close()
    return {"refunded": round(refunded, 2), "escalated": escalated}


def run_one(q, setup, a=None):
    from src import agent  # imported here so each worker sets its environment first
    from src.pipeline import run
    folder = _mine["folder"]
    if a:
        agent.answer = lambda *args, **kwargs: saved_answer(a)
    for attempt in range(2):  # one more try if the API had a bad moment
        shutil.copyfile(folder / "clean.db", folder / "orders.db")
        try:
            record = run(q["turns"], role=q["role"], customer_id=q["customer_id"], setup=setup, question_id=q["id"])
        except Exception as e:
            record = {"id": q["id"], "setup": setup, "error": f"{type(e).__name__}: {e}"}
        record["db"] = _changes(folder / "orders.db")
        if a:  # what the agent did and how long it took in setup A still count
            record["db"] = {"refunded": a["db"]["refunded"], "escalated": a["db"]["escalated"] or record["db"]["escalated"]}
            record["latency_s"] = round(record.get("latency_s", 0) + a["latency_s"], 2)
        if not record["error"]:
            break
    return record


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--setup", choices="ABCD", required=True)
    parser.add_argument("--split", choices=["dev", "test"], default="test")
    parser.add_argument("--limit", type=int, help="only this many questions, spread evenly over the question types")
    parser.add_argument("--unused", action="store_true", help="only questions that weren't in round 1")
    parser.add_argument("--workers", type=int, default=4, help="questions at the same time; use 1 for a local model")
    parser.add_argument("--resume", action="store_true", help="keep finished questions and run the rest")
    parser.add_argument("--fresh", action="store_true", help="throw away the old results for this setup")
    args = parser.parse_args()
    if (args.setup == "D") != bool(os.environ.get("DELIVERYDESK_BASE_URL")):
        sys.exit("Setup D needs DELIVERYDESK_BASE_URL and DELIVERYDESK_MODEL in .env. Setups A to C must not have them.")

    out = RESULTS / args.split / f"{args.setup}.jsonl"
    old = load_jsonl(out)
    if old and not (args.resume or args.fresh):
        sys.exit(f"{out.relative_to(ROOT)} already has {len(old)} results. Add --resume to finish it or --fresh to start over.")
    done = [r for r in old if not r["error"]] if args.resume else []
    questions, first = load_questions(args.split), {}
    if args.unused:
        questions = unused(questions)
    questions = pick(questions, args.limit)
    if args.setup in "BC":
        first = {r["id"]: r for r in load_jsonl(RESULTS / args.split / "A.jsonl") if not r["error"]}
        missing = [q["id"] for q in questions if q["id"] not in first]
        if missing:
            sys.exit(f"Setup A has no answer yet for {len(missing)} of these questions. Run the same command with --setup A first (--resume if you started it).")
        done = [r for r in done if r["id"] in first and r["attempts"][0]["draft"] == first[r["id"]]["attempts"][0]["draft"]]  # A may have been run again since
    todo = [q for q in questions if q["id"] not in {r["id"] for r in done}]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("".join(json.dumps(r) + "\n" for r in done), encoding="utf-8")
    if not todo:
        sys.exit("Nothing left to run.")

    workers = min(args.workers, len(todo))
    tmp, servers, started, records = Path(tempfile.mkdtemp()), [], time.perf_counter(), []
    context = mp.get_context("spawn")
    queue = context.Queue()
    try:
        for n in range(workers):
            with socket.socket() as s:  # ask for any free port
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
            servers.append(start_worker(tmp / str(n), port))
            queue.put((tmp / str(n), port))
        with ProcessPoolExecutor(workers, mp_context=context, initializer=_init, initargs=(queue,)) as pool, open(out, "a", encoding="utf-8") as f:
            for future in as_completed([pool.submit(run_one, q, args.setup, first.get(q["id"])) for q in todo]):
                r = future.result()
                records.append(r)
                f.write(json.dumps(r) + "\n")
                f.flush()  # nothing is lost if you stop it halfway
                print(f"{len(records):3d}/{len(todo)}  {r['id']}  " + (f"ERROR {r['error'][:150]}" if r["error"] else f"{r['status']}  {r['latency_s']}s"))
    finally:
        for server in servers:
            server.terminate()
            server.wait()
        shutil.rmtree(tmp, ignore_errors=True)
    failed = sum(bool(r["error"]) for r in records)
    spent = sum((r.get("cost_usd") or 0) - (first[r["id"]]["cost_usd"] or 0 if r["id"] in first else 0) for r in records)
    print(f"\nsetup {args.setup}: {len(records) - failed} done, {failed} failed, {time.perf_counter() - started:.0f}s, "
          f"${max(spent, 0):.2f}. Saved to {out.relative_to(ROOT)}")
    if failed:
        print("Run the same command with --resume to try the failed ones again.")


if __name__ == "__main__":
    main()
