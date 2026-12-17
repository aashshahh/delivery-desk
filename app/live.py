"""Runs a question through src/pipeline.py and reports each step while it happens, so the website can show the assistant thinking.

The pipeline itself isn't changed. Four of the functions it calls are wrapped here, and each wrapper says what went in or came out.
"""
import queue
import threading
from concurrent.futures import ThreadPoolExecutor

from src import agent, pipeline
from src.guardrail import tool_output

_lock = threading.Lock()  # one question at a time, so steps from two chats can't mix
_pool = ThreadPoolExecutor(4)
_steps = None  # where the running question reports to


def _tell(step, **facts):
    if _steps:
        _steps.put((step, facts))


def _wrap(module, name, before=None, after=None):
    original = getattr(module, name)

    def wrapped(*args, **kwargs):
        if before:
            before(*args)
        result = original(*args, **kwargs)
        if after:
            after(args, result)
        return result
    setattr(module, name, wrapped)


if not hasattr(pipeline, "_reports_steps"):  # Streamlit can load this file twice
    pipeline._reports_steps = True
    _wrap(agent, "retrieve", before=lambda question, *a: _tell("finding", question=question),
          after=lambda args, found: _tell("writing", passages=found))
    _wrap(agent, "answer", after=lambda args, r: _tell("answered", condensed=r["condensed"], draft=r["draft"],
                                                       tool_calls=[{**c, "output": tool_output(c)} for c in r["tool_calls"]]))
    _wrap(pipeline, "check", before=lambda draft, *a: _tell("checking"), after=lambda args, verdict: _tell("checked", draft=args[0], check=verdict))
    _wrap(agent, "rewrite", before=lambda *a: _tell("rewriting"))


def run(history, **options):
    """Yield what is known so far after every step. The last one is the finished record from the pipeline."""
    steps = queue.Queue()

    def work():
        global _steps
        with _lock:
            _steps = steps
            try:
                return pipeline.run(history, **options)
            finally:
                _steps = None
                steps.put(None)
    job = _pool.submit(work)
    so_far = {"now": "reading", "condensed": {}, "passages": [], "tool_calls": None, "attempts": []}
    yield so_far
    while (step := steps.get()) is not None:
        now, facts = step
        if now == "finding":
            so_far["condensed"] = {"question": facts["question"]}
        elif now == "checked":
            so_far["attempts"].append({"draft": facts["draft"], "check": facts["check"]})
        else:
            so_far.update({k: v for k, v in facts.items() if k in so_far})
        so_far["now"] = now
        yield so_far
    yield job.result()  # raises here if the pipeline failed
