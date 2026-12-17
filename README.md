# DeliveryDesk

AI support assistant for a food delivery app (FE 524 final project, Group 4). It answers customer and courier
questions from company policy, looks up orders, checks refund eligibility, and hands off to a human when unsure.
See `docs/proposal.pdf` for the full plan.

## Layout

| Path | What |
|---|---|
| `src/policy.py` | Refund rules in plain Python (numbers from the rulebook, DDR-xx) |
| `src/order_api.py` | FastAPI order service over SQLite |
| `src/tools.py`, `src/mcp_server.py` | The four agent tools, exposed over MCP |
| `src/agent.py` | Condense question, retrieve, answer with tools. `answer(history)`, and `rewrite()` for the guardrail |
| `src/ingest.py`, `src/retrieval.py` | Build the ChromaDB article index; `retrieve()` searches it |
| `src/interfaces.py` | Old placeholder `retrieve()`, no longer used by the agent |
| `scripts/make_orders.py` | Builds `data/orders.db` (82 mock orders, 17 edge cases: IDs 9001-9017) |
| `data/policy_facts.md` | The 22 rules (DDR-xx). Every number comes from here |
| `data/articles/`, `data/catalogue.csv` | 46 help articles (30 customer, 16 courier) and their index |
| `data/` | `orders.db`, `fewshot.json` |
| `eval/questions_adversarial.jsonl` | 25 questions that push for policies we don't have |
| `eval/questions_retrieval.jsonl`, `eval/check_retrieval.py` | 54 everyday questions, at least one per article, and the top 5 hit rate on them |
| `tests/` | Order service, refund policy, agent and knowledge base tests (no key needed) |
| `docs/` | Assignment sheet, proposal, rulebook draft |

Still to add: guardrail and pipeline (Aash), evaluation and Streamlit app (Sanat).

## Interface for the pipeline (agreed contract)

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

## Run

```
uv sync
cp .env.example .env            # then put your OpenAI key in .env
uv run python scripts/make_orders.py
uv run --env-file .env python -m src.ingest                # build the article index; rerun after editing an article
uv run --env-file .env python eval/check_retrieval.py      # top 5 hit rate
uv run pytest
uv run --env-file .env python scripts/run_agent_cases.py   # 16 edge cases through the real agent (needs the key)
uv run uvicorn src.order_api:app                                      # terminal 1
uv run --env-file .env python -m src.agent "Order 9001 came without the garlic knots."   # terminal 2
```

Refunds are saved in `data/orders.db`, so the same refund is denied the second time. Before a demo, run `uv run python scripts/make_orders.py` to reset it.

The order database uses a frozen clock (Dec 12, 2026 noon) so the 24-hour and 30-day rules give the same answers every run.
