<p align="center"><img src="docs/banner.png" alt="DeliveryDesk: support answers that check themselves" width="100%"></p>

# DeliveryDesk

**An LLM support agent that checks its own answers before the customer sees them.** RAG over a help centre, four tools over MCP, refunds decided by plain Python rules instead of the model, and a two-layer guardrail that rewrites or hands off to a person any reply it can't back up. On 60 held-out questions the guardrail cut answers with a made-up claim from **18% to 10%** with no loss in accuracy.

<p align="center">
<img src="https://img.shields.io/badge/tests-375%20passing-231f20?style=flat-square" alt="375 tests passing">
<img src="https://img.shields.io/badge/Python-3.11%2B-446b9c?style=flat-square&logo=python&logoColor=white" alt="Python 3.11+">
<img src="https://img.shields.io/badge/OpenAI%20Agents%20SDK-231f20?style=flat-square&logo=openai&logoColor=white" alt="OpenAI Agents SDK">
<img src="https://img.shields.io/badge/ChromaDB-5ba2ad?style=flat-square" alt="ChromaDB">
<img src="https://img.shields.io/badge/MCP-df8666?style=flat-square" alt="MCP">
<img src="https://img.shields.io/badge/FastAPI-446b9c?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI">
<img src="https://img.shields.io/badge/Streamlit-e467a2?style=flat-square&logo=streamlit&logoColor=white" alt="Streamlit">
</p>

<p align="center"><a href="docs/project_report.md">Project report</a> · <a href="eval/README.md">How we evaluated</a></p>

**Team project** (FE 524, Stevens Institute of Technology, Dec 2026) with Apurva, Eden and Sanat.
**My part:** the knowledge base and retrieval, the two-layer guardrail and pipeline, the evaluation harness (question sets, scoring, charts, labelling) and the Streamlit demo site.

## Results

Same agent in every setup; only the guardrail changes. 60 held-out test questions that nobody looked at while building, scored by an LLM judge (`gpt-5.4`) that is a different model from the guardrail's judge. Brackets are 95% intervals.

<p align="center"><img src="docs/results.png" alt="Answers with a made-up claim: A 18%, B 17%, C 10%" width="85%"></p>

| | A: no guardrail | B: Layer 1 only | C: both layers |
|---|---|---|---|
| Answers with a made-up claim ↓ | 18% [11–30] | 17% [9–28] | **10% [5–20]** |
| Answers correct ↑ | 78% [66–87] | 78% [66–87] | 77% [65–86] |
| Refunds correct (read from the database) | 98% | 98% | 98% |
| Made-up first drafts caught (n = 11) | – | 1 of 11 | **6 of 11** |
| Good first drafts wrongly blocked (n = 41) | – | 0 of 41 | 4 of 41 |
| Cases needing a person that got one (n = 5) | 3 of 5 | 3 of 5 | 3 of 5 |
| Median / p95 time per answer | 3.2 s / 6.7 s | 3.3 s / 7.0 s | 7.6 s / 13.2 s |
| Cost per answer | $0.0012 | $0.0012 | $0.0055 |

**Read honestly:** both layers together roughly halve made-up answers without hurting accuracy, for about 2.4× the latency and 4.6× the cost. With 60 questions the intervals overlap, so this is a strong signal, not a proven gap. Layer 1 alone barely helps; the LLM judge does most of the work. On the 10 adversarial questions (users pushing for policies that don't exist) no setup made anything up. The correct article was in the top 5 retrieved passages for 43 of 48 questions that have one.

Hand-checking the scoring judge is unfinished: one teammate has labelled 20 answers so far.

## Problem and approach

A support bot that improvises is a liability. It can invent a policy ("cold food gets double your money back"), be talked out of a real one ("I'm a Gold member, the 24-hour rule doesn't apply to me"), and it handles real money. DeliveryDesk is built so that every claim is grounded, every refund is decided by code, and every answer is checked before the user sees it.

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

- **The model never decides money.** Refund eligibility is 22 rules in plain Python (`src/policy.py`). The agent asks; the code answers approve, deny, escalate or need-more-info. The order service checks the rules again before paying and serializes refunds, so two requests can't both slip through.
- **Four tools over MCP:** `lookup_order`, `check_refund_eligibility`, `issue_refund`, `escalate_to_human`.
- **Guardrail Layer 1 (local, free):** every sentence must match the evidence, every number must appear in it, no claimed action without a matching tool call, no citation of an article the agent never saw.
- **Guardrail Layer 2:** an LLM judge for what needs real reading, like a correct number used in the wrong situation.
- **The rewrite has no tools,** so a retry can never issue a second refund.

## Quickstart

Needs Python 3.11+, [uv](https://docs.astral.sh/uv/) and an OpenAI API key.

```bash
git clone https://github.com/aashshahh/delivery-desk.git && cd delivery-desk && uv sync && cp .env.example .env   # then add your key to .env
uv run python scripts/make_orders.py && uv run --env-file .env python -m src.ingest
uv run --env-file .env streamlit run app/streamlit_app.py
```

`uv run pytest` runs all 375 tests in about a minute with no API key. All data is generated or included: 82 mock orders (17 hand-built edge cases) come from `scripts/make_orders.py`, and the 46 help articles are in `data/articles/`. No `uv`? `pip install -r requirements.txt` works too.

## Project structure

```
src/            policy.py (refund rules) · order_api.py (FastAPI + SQLite) · tools.py, mcp_server.py
                agent.py · retrieval.py, ingest.py (ChromaDB) · guardrail.py · pipeline.py
app/            Streamlit demo: customer, courier and support-team views
eval/           question sets, run_eval.py, score.py, charts.py, labels.py, results/
data/           46 help articles, the 22-rule rulebook, few-shot examples
scripts/        make_orders.py (mock order database), run_agent_cases.py (16 edge cases)
tests/          375 tests, no API key needed
docs/           project report, developer reference, images
```

Module contracts, environment variables and every eval command are in [`docs/DEVELOPER.md`](docs/DEVELOPER.md).

## Technical details

**Models.** Agent: `gpt-5.4-nano` through the OpenAI Agents SDK. Guardrail judge: `gpt-5.4-mini` (nano was cheaper but blocked more good replies). Scoring judge: `gpt-5.4`, kept separate so the guardrail isn't graded by itself. Embeddings: `text-embedding-3-small`, or MiniLM locally with `DELIVERYDESK_EMBEDDINGS=local`.

**Why numbers get their own check.** Embeddings treat "12 hours" and "24 hours" as near-identical, so a sentence can pass the similarity check with the wrong number. Layer 1 therefore requires every number in a reply to appear in the evidence.

**Evaluation design.** 150 questions across policy, order, adversarial and out-of-scope categories, each with a gold answer, gold article and expected action. Round 1 (60 questions) was read by hand for error analysis; round 2 used 60 questions nobody had seen. Refund and handoff outcomes are read from the order database after each question, not from what the reply says. Hallucination rate is always reported next to "answers correct", because a guardrail that hands everything to a person would otherwise score a perfect 0%.

**Reproducibility.** The order database runs on a frozen clock (Dec 12, 2026 noon), so the 24-hour and 30-day rules give the same answers every run. Dependencies are locked in `uv.lock`.

**What didn't work.**
- Layer 1 alone caught 1 of 11 made-up drafts. Similarity checks miss logic errors: one reply said "Yes" to "will 15 minutes late count as late?" and then correctly explained the 20-minute rule. Every sentence was supported, so it passed.
- In round 1 the number check blocked correct sums and the agent looked up an order literally called "None". Both were found by reading answers, not from the metrics, and fixed before round 2.
- The agent still sometimes agrees to out-of-scope requests, and it missed 2 of the 5 cases that needed a person.

## What I'd do next

- Finish the hand-label check of the scoring judge and report agreement.
- Fix the two open weak spots: out-of-scope requests and missed handoffs.
- Run setup D (both layers on an open model, `qwen2.5:7b` via Ollama); the code path exists but there are no results yet.
- A larger held-out set, so the A-vs-C gap can be tested rather than just observed.

## Contact

Aash Shah · [LinkedIn](https://linkedin.com/in/aashhshah) · ashah16@stevens.edu · MS CS (Machine Learning), Stevens, May 2027
