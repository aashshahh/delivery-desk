<p align="center"><img src="docs/banner.png" alt="DeliveryDesk: support answers that check themselves" width="100%"></p>

<p align="center">
<img src="https://img.shields.io/badge/Python-446b9c?style=flat-square&logo=python&logoColor=white" alt="Python">
<img src="https://img.shields.io/badge/OpenAI%20API-231f20?style=flat-square&logo=openai&logoColor=white" alt="OpenAI API">
<img src="https://img.shields.io/badge/ChromaDB-5ba2ad?style=flat-square" alt="ChromaDB">
<img src="https://img.shields.io/badge/MCP-df8666?style=flat-square" alt="MCP">
<img src="https://img.shields.io/badge/FastAPI-446b9c?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI">
<img src="https://img.shields.io/badge/Streamlit-e467a2?style=flat-square&logo=streamlit&logoColor=white" alt="Streamlit">
<img src="https://img.shields.io/badge/tests-375%20passing-231f20?style=flat-square" alt="375 tests passing">
</p>

**An LLM support agent for a food delivery app that is built to refuse to make things up.** Customers and couriers ask questions; it answers from the company's rulebook, looks up their order, pays refunds only when deterministic policy code says yes, and hands the chat to a person when it isn't sure.

FE 524 final project at Stevens Institute of Technology, Group 4: Aash Shah, Apurva, Eden, Sanat.

## The problem

A support bot that improvises is a liability. It can invent a policy ("cold food gets double your money back"), be talked out of a real one ("I'm a Gold member, the 24-hour rule doesn't apply to me"), and it handles real money. DeliveryDesk is designed so that every claim it makes is grounded, every refund is decided by code rather than the model, and every answer is checked before the user sees it.

## How it works

```mermaid
flowchart LR
    Q([User message]):::ink --> C[Condense question<br/>who is asking, which order]:::card
    C --> R[Retrieve top 5 of<br/>46 help articles]:::card
    R --> A[Agent drafts reply<br/>with 4 MCP tools]:::blue
    A --> G{Guardrail<br/>2 layers}:::pink
    G -- passes --> U([Reply + cited sources]):::teal
    G -- fails --> W[Rewrite once<br/>no tools]:::card
    W --> G2{Check again}:::pink
    G2 -- passes --> U
    G2 -- fails --> H([Hand off to a person]):::orange

    classDef ink fill:#231f20,color:#fffaf5,stroke:#231f20
    classDef card fill:#fffaf5,color:#231f20,stroke:#231f20
    classDef blue fill:#446b9c,color:#fffaf5,stroke:#231f20
    classDef pink fill:#e467a2,color:#fffaf5,stroke:#231f20
    classDef teal fill:#5ba2ad,color:#fffaf5,stroke:#231f20
    classDef orange fill:#df8666,color:#231f20,stroke:#231f20
```

- **The model never decides money.** Refund eligibility lives in plain Python (`src/policy.py`, 22 rules). The agent asks; the code answers approve, deny, escalate or need-more-info. The order service checks the rules again before paying, and serializes refunds so two requests can't both slip through.
- **Four tools, exposed over MCP:** `lookup_order`, `check_refund_eligibility`, `issue_refund`, `escalate_to_human`.
- **Guardrail, Layer 1 (free, local):** every sentence must match the evidence, every number must appear in it (embeddings think "12 hours" ≈ "24 hours", so numbers get their own check), no claimed action without a matching tool call, no citation of an article it never saw.
- **Guardrail, Layer 2:** an LLM judge for what needs real reading, like a correct number used in the wrong situation.
- **The rewrite has no tools**, so a retry can never issue a second refund.

## Results

Four setups, same agent, only the guardrail changes. Scored on **60 held-out test questions nobody looked at while building**, with an LLM judge; the team hand-labelled a sample of answers to check that judge.

<p align="center"><img src="docs/results.png" alt="Answers with a made-up claim: A 18%, B 17%, C 10%" width="90%"></p>

| | A: no guardrail | B: Layer 1 | C: both layers |
|---|---|---|---|
| Answers with a made-up claim | 18% | 17% | **10%** |
| Answers correct | 78% | 78% | 77% |
| Refunds correct (read from the database) | 98% | 98% | 98% |
| Made-up drafts caught | – | 9% | **55%** |
| Good drafts wrongly blocked | – | 0% | 10% |
| Median time per answer | 3.2 s | 3.3 s | 7.6 s |
| Cost per answer | $0.0012 | $0.0012 | $0.0055 |

**Reading it honestly:** both layers together cut made-up answers roughly in half without hurting accuracy, at about 2× the latency and 4.6× the cost. With 60 questions the confidence intervals overlap, so this is a strong signal, not a proven gap. Layer 1 alone barely helps; the LLM judge does most of the work. On the 10 adversarial questions (users pushing for policies that don't exist), no setup made anything up.

## What I learned

- **Hallucination rate alone is a misleading metric.** A guardrail that hands every chat to a person scores 0% made-up. We always report it next to "answers correct" so that failure mode can't hide.
- **Similarity checks miss logic errors.** One reply said "Yes" to "will 15 minutes late count as late?" and then correctly explained the 20-minute rule. Every sentence was supported, so it passed. Catching contradictions needs reasoning, which is why Layer 2 exists.
- **Errors found by reading, not by metrics.** Round 1 showed the number check blocking correct sums and the agent looking up an order literally called "None". We fixed both, then evaluated on questions held out from that round.
- **Open weak spots:** the agent sometimes agrees to out-of-scope requests, and it missed 2 of 5 cases that needed a human. Those are the next things to fix.

## Run it

```bash
uv sync && cp .env.example .env        # add your OpenAI key to .env
uv run python scripts/make_orders.py && uv run --env-file .env python -m src.ingest
uv run --env-file .env streamlit run app/streamlit_app.py
```

`uv run pytest` runs all 375 tests with no API key. Full evaluation instructions are in [`eval/README.md`](eval/README.md).

---

## Developer reference

The sections below are the team's working contract for the pipeline, the app and the evaluation.

### Layout

| Path | What |
|---|---|
| `src/policy.py` | Refund rules in plain Python (numbers from the rulebook, DDR-xx) |
| `src/order_api.py` | FastAPI order service over SQLite |
| `src/tools.py`, `src/mcp_server.py` | The four agent tools, exposed over MCP |
| `src/agent.py` | Condense question, retrieve, answer with tools. `answer(history)`, and `rewrite()` for the guardrail |
| `src/guardrail.py` | Checks a draft. Layer 1: similarity, numbers, claimed actions, citations. Layer 2: LLM judge |
| `src/pipeline.py` | The whole assistant: answer, check, rewrite once, hand off to a person, log a trace. `run(history, setup)` |
| `src/ingest.py`, `src/retrieval.py` | Build the ChromaDB article index; `retrieve()` searches it |
| `src/interfaces.py` | Old placeholder `retrieve()`, no longer used by the agent |
| `scripts/make_orders.py` | Builds `data/orders.db` (82 mock orders, 17 edge cases: IDs 9001-9017) |
| `data/policy_facts.md` | The 22 rules (DDR-xx). Every number comes from here |
| `data/articles/`, `data/catalogue.csv` | 46 help articles (30 customer, 16 courier) and their index |
| `data/` | `orders.db`, `fewshot.json` |
| `eval/questions_adversarial.jsonl` | 25 questions that push for policies we don't have |
| `eval/questions_retrieval.jsonl`, `eval/check_retrieval.py` | 54 everyday questions, at least one per article, and the top 5 hit rate on them |
| `eval/check_guardrail.py` | Runs the guardrail on `guardrail_drafts.jsonl` (44 drafts for tuning it) and `guardrail_holdout.jsonl` (24 for checking, don't tune on these) |
| `traces/example.jsonl` | One trace line showing the log format. Real traces stay out of git |
| `app/streamlit_app.py`, `app/content.json` | The website (home, order, deliver, support, team inbox, help centre, results), and every word on it |
| `app/world.py` | The live side of the demo: people sign in with their own name, orders move by themselves, couriers press buttons, everyone gets updates |
| `app/live.py` | Reports each step of the pipeline while it runs, so the chat can show the assistant thinking |
| `app/ticket.py`, `app/style.css`, `app/static/` | Draws those steps as a route; the look; the fonts, logo and our own illustrations. Design guidance: [unslop](https://github.com/heydamir/unslop) by Damir Sokolovsky (CC BY 4.0), [taste-skill](https://github.com/Leonxlnx/taste-skill) and [design-motion-principles](https://github.com/kylezantos/design-motion-principles) (MIT) |
| `tests/` | Order service, refund policy, agent, knowledge base and guardrail tests (no key needed) |
| `docs/` | Assignment sheet, proposal, rulebook draft |

See `eval/README.md` for how the evaluation works.

### Interface for the app and the evaluation

`from src.pipeline import run`; `run(history, role="customer", customer_id="C001", setup="C", question_id="q1")` runs one question and returns a dict.
The same dict is added as one line to `traces/<setup>.jsonl`, so scoring can read the file. Only `history` is required.

| Setup | Guardrail |
|---|---|
| `A` | none |
| `B` | Layer 1 only |
| `C` | both layers |
| `D` | both layers, on the open model (set `DELIVERYDESK_BASE_URL` and `DELIVERYDESK_MODEL`) |

| Key | Meaning |
|---|---|
| `reply` | what the user sees |
| `status` | `unchecked` (setup A), `passed`, `retried` (passed after one rewrite) or `escalated` (blocked twice, so a person gets it) |
| `sources` | ids of the articles the reply is based on, for the app to show |
| `attempts` | each draft with its check: Layer 1 scores and problems, Layer 2 verdict |
| `passages`, `tool_calls`, `condensed`, `history` | what the reply was based on |
| `latency_s`, `usage`, `cost_usd` | totals for the question, judge and rewrite included |
| `error` | set when the check itself failed, for example an API timeout. The status is then `escalated`, so leave these out of the scores |
| `id`, `time`, `setup`, `model`, `judge_model` | which run this was |

A handoff can come from the guardrail (`status` is `escalated`) or from the agent (`escalate_to_human` in `tool_calls`). Traces are added to the end of the file,
so delete the old file before a full run. Reset `data/orders.db` too, or refunds from the last run change the answers.

### Interface for the pipeline (agreed contract)

`from src.agent import answer`; `answer(history)` where `history` is `[{"role": "user"|"assistant", "content": str}, ...]`, last item from the user.
It returns a dict:

| Key | Meaning |
|---|---|
| `draft` | reply text, before any guardrail |
| `cited` | article ids of the passages it relied on |
| `passages` | what `retrieve()` returned: `{"article_id", "text", "score"}` |
| `condensed` | `{question, role, issue_type, order_id}` |
| `tool_calls` | `[{name, arguments, output}]`, for the trace log |
| `usage` | `{requests, input_tokens, output_tokens, total_tokens}` across every model call for this answer |
| `model` | model name used |

`from src.retrieval import retrieve`; `retrieve(question, k=5, audience=None)` returns `[{"article_id", "text", "score"}]`, best first. `score` is cosine similarity.
Articles are embedded with OpenAI `text-embedding-3-small`. Set `DELIVERYDESK_EMBEDDINGS=local` to use MiniLM on your machine instead (no key), then run `src.ingest` again.

Question files have one JSON object per line: `id`, `category`, `role`, `turns` (same shape as `history`), `order_id`, `gold_answer`, `gold_article`,
`expected_action` (`answer`, `call_tool`, `escalate` or `refuse`). Adversarial ones add `trap`, the false claim the reply must not agree with.

`answer(history, role="customer", customer_id="C001")` is how the app should call it: `role` picks which articles are searched, and with `customer_id`
the tools only reach that customer's orders. Both are optional. Without `role` the model guesses it from the chat. It is safe to call from several threads.

`rewrite(history, first, problems)` redoes a draft the guardrail rejected. `first` is the dict from `answer()`, `problems` is a list of strings, and it returns
the same keys. It has no tools, so a retry can't issue a second refund. Call it instead of calling `answer()` again.

Chats over 8 messages are summarized first. Set `DELIVERYDESK_BASE_URL` (e.g. `http://localhost:11434/v1`) and `DELIVERYDESK_MODEL` to run the open model (setup D).

Refund policy: the agent refunds as soon as the policy check says `approve` and the user reported the problem; it only asks first when the customer must pick cash or credit.
We do not add a separate "are you sure?" turn, so single-turn evaluation questions can finish in one answer.

Item refunds count units: `["Fries", "Fries"]` means two fries. "Says delivered but I never got it" always goes to a person. The $50 limit (DDR-07) counts
earlier refunds on the same order.

### Run

```
uv sync
cp .env.example .env            # then put your OpenAI key in .env
uv run python scripts/make_orders.py
uv run --env-file .env python -m src.ingest                # build the article index; rerun after editing an article
uv run --env-file .env python eval/check_retrieval.py      # top 5 hit rate
uv run pytest
uv run --env-file .env python scripts/run_agent_cases.py   # 16 edge cases through the real agent (needs the key)
uv run --env-file .env python scripts/run_agent_cases.py C # the same cases through the whole pipeline in setup C
uv run python eval/check_guardrail.py                      # Layer 1 on the test drafts; --judge adds Layer 2, --compare tries two judge models (both need the key)
uv run --env-file .env streamlit run app/streamlit_app.py  # the website. It starts its own order service on a throwaway database. Open it in two windows to show the customer and the courier
uv run uvicorn src.order_api:app                                      # terminal 1
uv run --env-file .env python -m src.pipeline "Order 9001 came without the garlic knots." --setup C   # terminal 2
```

Refunds are saved in `data/orders.db`, so the same refund is denied the second time. Before a demo, run `uv run python scripts/make_orders.py` to reset it.

The order database uses a frozen clock (Dec 12, 2026 noon) so the 24-hour and 30-day rules give the same answers every run.
