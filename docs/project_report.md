# DeliveryDesk: Project Report

FE 524 final project, Group 4.

## 1. The short version

DeliveryDesk is a chat helper for a food delivery app. Customers and couriers (the people who drive the food) can ask it questions. It answers from the company's own rules. It can look up an order. It can give a refund when the rules say yes. When it is not sure, it hands the chat to a real person.

The main idea is simple: **a chatbot should never make up a rule or hand out money it should not.** So we built the helper in layers, and each layer checks the one before it.

## 2. What problem are we fixing?

When something goes wrong with a delivery, people need help fast. A missing burger, a cold pizza, a driver stuck outside a closed restaurant. Today a human has to read each message, find the rule, look at the order, and decide.

A normal chatbot (like a plain ChatGPT) is risky here for three reasons:

- **It can make things up.** It might say "cold food gets double your money back" when no such rule exists.
- **It can be talked into things.** A customer can say "I'm a Gold member, so the 24-hour rule doesn't apply to me," and a weak bot may just agree.
- **It handles real money.** A wrong refund costs the company. A wrong "no" upsets the customer.

So we made one that sticks to the rulebook.

## 3. How it works, step by step

Here is what happens when someone sends a message:

1. **The question is cleaned up.** The helper rewrites the message as a clear, stand-alone question. It also works out who is asking (customer or courier) and which order they mean.
2. **It looks up the right help articles.** We have 46 help articles. The helper finds the five that fit the question best. A customer only sees customer articles, and a courier only sees courier articles.
3. **The AI writes an answer.** It can use four tools (see below) to look at the real order and to issue refunds.
4. **A checker reads the answer before the person sees it.** This is the "guardrail." If the answer breaks a rule, it is sent back to be fixed, once.
5. **If it still fails, a person takes over.** The chat goes to a human with a short summary. The user is told this plainly.
6. **Everything is saved.** Each question gets one line in a log file, so we can score the results later.

Long chats (more than 8 messages) are shortened into a summary first, so the helper does not lose track.

## 4. The main parts

### The rulebook (`data/policy_facts.md`)
There are 22 rules, named DDR-01 to DDR-22. Some examples:

- Report a problem within 24 hours of delivery.
- A refund up to $50 can be approved by the machine. Anything bigger needs a person.
- At most 2 automatic refunds per customer every 30 days.
- More than 20 minutes late: delivery fee back plus $5. An hour or more late: delivery fee plus $10.
- Any allergic reaction, sickness, or object in the food goes straight to a person.

Every number in the project comes from this one file. If a number changes, we change it there first.

### The refund rules in plain code (`src/policy.py`)
This is a very important choice. **The AI does not decide who gets a refund. Normal Python code does.** The AI only asks the code, "Is this allowed?" The code answers with one of four results: approve, deny, escalate (send to a person), or need more info.

We did it this way because an AI can be tricked or can guess wrong. Plain code gives the same answer every time.

The code also catches sneaky cases. For example, it counts refunds already given on the same order, so nobody can split a $90 refund into three small ones to get past the $50 limit.

### The order service (`src/order_api.py`)
A small web service that sits on top of a small database of fake orders. It does four things: show an order, check if a refund is allowed, issue a refund, and pass a case to a person.

There is a second safety check here. Even if the AI asks for a refund by mistake, the service checks the rules again and says no if the rules say no. It also handles one refund at a time, so two requests sent at once cannot both slip through.

If the app says who is signed in, a customer can only see their own orders.

### The four tools (`src/tools.py`, `src/mcp_server.py`)
These are the only things the AI can do:

| Tool | What it does |
|---|---|
| `lookup_order` | Gets the items, prices, times, and past refunds for an order |
| `check_refund_eligibility` | Asks the rule code if a refund is allowed. Does not give money |
| `issue_refund` | Gives the refund, but only if the rule code said yes |
| `escalate_to_human` | Passes the case to a person with a short summary and the chat |

The tools are shared through MCP, a standard way to give an AI its tools.

### The help articles and search (`data/articles/`, `src/ingest.py`, `src/retrieval.py`)
There are 46 short articles: 30 for customers and 16 for couriers. Each one is split into small pieces and turned into numbers that capture its meaning. They are stored in a database called ChromaDB. When someone asks a question, we turn it into numbers too and find the closest pieces. This is called retrieval.

By default we use OpenAI to make those numbers. There is also a "local" setting that runs on the laptop with no key.

### The agent (`src/agent.py`)
This is the AI part. It gets the question, the five articles, and the four tools. Its instructions say things like:

- Only state a policy if one of the articles backs it up.
- Always look up the order before talking about it.
- Never work out a refund amount yourself. Ask the rule code.
- Cite the article, like [CUS-01].
- When unsure, send it to a person.

It also has some worked examples (`data/fewshot.json`) to copy the tone from.

### The guardrail (`src/guardrail.py`)
This is the checker. It has two layers.

**Layer 1 runs on the laptop, costs nothing, and needs no key.** It checks four things:
- Does each sentence match something in the articles or the order data? (If not, it may be invented.)
- Is every number in the answer found in the evidence? ("12 hours" looks a lot like "24 hours" to a meaning-matcher, so numbers get their own check.)
- Did the answer say "I've refunded you" or "I've passed this on" when no tool actually did that?
- Did it cite an article it never saw?

**Layer 2 is a second AI that acts as a judge.** It catches the things that need real reading, like a correct number used in the wrong situation.

If a draft fails, it is rewritten once. The rewrite has no tools, so it cannot refund twice. If it fails again, a person gets the chat. If a refund already went through before the block, the user is still told about it.

### The pipeline (`src/pipeline.py`)
This glues it all together. You call one function, `run(...)`, and get back the reply, a status, the sources, the cost, the time taken, and a full record of what happened. It supports four test setups so we can compare them:

| Setup | What it uses |
|---|---|
| A | No guardrail |
| B | Layer 1 only |
| C | Both layers |
| D | Both layers, on a free open model that runs on the laptop |

The status of a reply is one of: `unchecked`, `passed`, `retried` (fixed after one rewrite), or `escalated` (given to a person).

## 5. The fake data

We made 82 fake orders (`scripts/make_orders.py`). 65 are random. 17 are hand-made "edge cases" (order numbers 9001 to 9017), built to test the tricky spots, such as exactly 20 minutes late, or an item already refunded.

The database uses a frozen clock (Dec 12, 2026, noon). Without this, the 24-hour and 30-day rules would give different answers on different days.

Refunds are saved in the database, so the same refund is refused the second time. Before a demo, run the build script again to reset it.

## 6. How we checked that it works

**Automatic tests.** There are 141 tests in `tests/`. They cover the order service, the refund rules, the agent, the help articles, and the guardrail. They need no API key. We ran them for this report and **all 141 passed.**

**Edge-case run.** We ran 16 of the tricky orders through the real agent. All 16 did the right thing (the right refund or the right handoff). One limit: this run checked what the agent did, not how well the reply was worded or whether it cited the right article.

**Question sets** (`eval/`):
- 54 everyday questions, at least one for every article, used to measure whether search finds the right article in its top 5.
- 25 "trap" questions that push for rules we do not have (like the double-refund one).
- 44 sample answers to tune the guardrail, and 24 more kept aside as a fair test. We did not tune on those 24.

**Bugs we hit and fixed:**
- Calling the agent many times in a row crashed it. The fix was to run everything on one shared background loop.
- The agent wrote rule numbers (DDR-xx) instead of article numbers when citing. The fix was a clearer instruction.

The model used in testing was `gpt-5.4-nano`. The guardrail judge defaults to the slightly bigger `gpt-5.4-mini`.

## 7. How to run it

```
uv sync
cp .env.example .env            # put your OpenAI key in .env
uv run python scripts/make_orders.py
uv run --env-file .env python -m src.ingest
uv run pytest
uv run uvicorn src.order_api:app                                   # terminal 1
uv run --env-file .env python -m src.pipeline "Order 9001 came without the garlic knots." --setup C   # terminal 2
```

## 8. What is still missing or weak

- **The app and the full scoring are not built yet.** The README says the Streamlit chat app and the evaluation are still to be added (Sanat's part). The pipeline is ready for them to plug into.
- **We have not scored the whole pipeline.** The edge-case run skipped the guardrail, the wording of replies, and the citations. So we cannot yet say how often the full system gets it right.
- **The guardrail can be too careful.** The cheaper judge model blocks more good answers than the bigger one.
- **Everything is fake.** The orders, the refunds, and the "human team" are all mock. Nothing here touches real money or real people.
- **Some rules were unclear in the draft rulebook.** We picked one reading and wrote it down in `policy_facts.md` (for example, exactly 20 minutes late does not count as late). The group should confirm those picks.
- **There are no saved git commits yet.** The folder is a git repository, but nothing has been committed.

## 9. Folder map

| Path | What is in it |
|---|---|
| `src/` | All the main code |
| `data/` | Rulebook, 46 articles, order database, examples |
| `eval/` | Question sets and scoring scripts |
| `tests/` | The 141 automatic tests |
| `scripts/` | Builds the fake orders; runs the 16 edge cases |
| `traces/` | One example log line (real logs stay out of git) |
| `docs/` | Assignment sheet, proposal, rulebook draft, write-up outline, this report |
| `chroma/` | The built search index (made by the ingest step) |
