# Evaluation

150 questions, four setups, one scoring judge, and a check of that judge against people.

| File | What |
|---|---|
| `questions.jsonl` | All 150 questions with gold answers. `split` says `dev` (30, for tuning) or `test` (120, never for tuning) |
| `run_eval.py` | Runs the questions through one setup and saves every trace |
| `score.py` | Scores the saved traces and writes the result tables |
| `charts.py` | Draws the charts from those tables |
| `labels.py` | Makes the hand-labelling sheets, then compares people with the judge |
| `questions_adversarial.jsonl` | The 25 adversarial questions, already included in `questions.jsonl` |
| `check_retrieval.py`, `check_guardrail.py` | Checks for one part at a time, used while building |

## Question fields

On top of the shared fields in the main README: `split`, `customer_id` (who is signed in) and `expected_refund` (dollars that should really be paid out).
Order questions also have `policy_check`, the issue and items. `tests/test_questions.py` runs it through the refund rules, so a gold answer can't disagree with the code.

`expected_action` is `call_tool` (look something up or pay a refund), `answer`, `escalate` (a person has to take it) or `refuse` (no such policy, or not allowed).
When a customer must first choose cash or credit, the right action is `answer`: ask, and don't pay yet.

## Run it

```
uv run --env-file .env python eval/run_eval.py --setup A --split dev --limit 5     # quick try, prints the time and cost
uv run --env-file .env python eval/run_eval.py --setup A --unused
uv run --env-file .env python eval/run_eval.py --setup B --unused
uv run --env-file .env python eval/run_eval.py --setup C --unused
uv run --env-file .env python eval/score.py                 # shows the price and asks first
uv run python eval/charts.py
uv run python eval/labels.py make        # everyone fills in their sheet in eval/labels/
uv run python eval/labels.py score
```

Run A before B and C. They check the drafts A saved, so you pay for the agent once, and any difference between the setups comes from the guardrail.

## Two rounds

`results/round1/` has 60 test questions run on the first version. We read those answers for the error analysis and fixed two causes: the number check blocked
correct sums, and the agent looked up an order called "None". We also told the scoring judge that offers and the user's own description of a problem aren't made-up claims.
Round 2, in `results/test/`, uses the 60 test questions nobody had looked at (`--unused`). Don't compare the two rounds number by number: the questions and the judge's
instructions both changed. Compare A, B and C inside one round.

To spend less, add `--limit 60` to all three: it takes half of every question type. Say in the write-up how many questions you ran.

Setup D, the open model, needs [Ollama](https://ollama.com) running and about 16 GB of memory. Only the model changes; retrieval still uses OpenAI embeddings.

```
ollama pull qwen2.5:7b
DELIVERYDESK_BASE_URL=http://localhost:11434/v1 DELIVERYDESK_MODEL=qwen2.5:7b uv run --env-file .env python eval/run_eval.py --setup D --workers 1
```

## How the numbers are worked out

- **Hallucination rate:** answers where the judge found at least one claim that the articles and tool results don't support.
- **Answers correct:** same outcome and key facts as the gold answer. A guardrail handoff is correct only if the question needed a person.
- **Refund correct, handoff correct:** read from the order database after each question, so it's what happened, not what the reply says.
- **Good drafts blocked (false block rate):** of the first drafts the judge calls supported and correct, how many the guardrail blocked. Some of these still pass after the rewrite.
- **Made-up drafts caught:** of the first drafts with a made-up claim, how many the guardrail blocked.
- **Time:** for B and C, the agent's time in setup A plus the time the guardrail added. Measured with 4 questions running at once, so one question alone is a bit faster. Use the same `--workers` for setups you compare.

A handoff message from the guardrail is counted as having nothing made up, so always show "answers correct" next to the hallucination rate.
Otherwise a guardrail that hands everything to a person would look perfect.

The guardrail and the scoring judge both read replies with a model. They use different prompts and different models, and the hand labels check the scoring one.
