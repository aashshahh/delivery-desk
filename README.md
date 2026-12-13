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
| `src/agent.py` | Condense question, retrieve, answer with tools. `answer(history)` |
| `src/interfaces.py` | Placeholder `retrieve()` until `src/retrieval.py` exists |
| `scripts/make_orders.py` | Builds `data/orders.db` (82 mock orders, 17 edge cases: IDs 9001-9017) |
| `data/` | `orders.db`, `fewshot.json` |
| `tests/` | Order service and refund policy tests |
| `docs/` | Assignment sheet, proposal, rulebook draft |

Still to add: articles and retrieval (Apurva), guardrail and pipeline (Aash), evaluation and Streamlit app (Sanat).

## Run

```
uv sync
cp .env.example .env            # then put your OpenAI key in .env
uv run python scripts/make_orders.py
uv run pytest
uv run uvicorn src.order_api:app                                      # terminal 1
uv run --env-file .env python -m src.agent "Order 9001 came without the garlic knots."   # terminal 2
```

The order database uses a frozen clock (Dec 12, 2026 noon) so the 24-hour and 30-day rules give the same answers every run.
