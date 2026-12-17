import csv
import json
import re
from datetime import timedelta

import pytest

from src import ingest, policy, retrieval

ROOT = ingest.ROOT
ARTICLES = {p.stem: ingest.load_article(p) for p in sorted(ingest.ARTICLES.glob("*.md"))}


def numbers(text):
    return {float(n) for n in re.findall(r"\d+(?:\.\d+)?", text)}


def rules():
    rows = re.findall(r"^\| (DDR-\d\d) \| [^|]+ \| ([^|]+) \|", (ROOT / "data" / "policy_facts.md").read_text(), re.M)
    return dict(rows)


def questions(name):
    return [json.loads(line) for line in (ROOT / "eval" / name).read_text().splitlines()]


def test_all_articles_present_and_match_the_catalogue():
    assert len(ARTICLES) == 46 and len(rules()) == 22
    with open(ROOT / "data" / "catalogue.csv", newline="") as f:
        catalogue = {row["article_id"]: row for row in csv.DictReader(f)}
    assert set(catalogue) == set(ARTICLES)
    for article_id, (meta, body) in ARTICLES.items():
        row = catalogue[article_id]
        assert (meta["id"], meta["title"], meta["audience"], meta["policy"]) == (
            article_id, row["title"], row["audience"], row["policy"])
        assert body.startswith(f"# {meta['title']}\n")


@pytest.mark.parametrize("article_id", ARTICLES)
def test_article_numbers_come_from_its_rules(article_id):
    meta, body = ARTICLES[article_id]
    cited = [] if meta["policy"] == "none" else meta["policy"].split(", ")
    allowed = set().union(*[numbers(rules()[r]) for r in cited])
    # Step numbers and worked examples are the only other numbers allowed.
    text = "\n".join(re.sub(r"^\d+\. ", "", line) for line in body.splitlines() if not line.startswith("Example:"))
    assert numbers(text) <= allowed, f"{numbers(text) - allowed} not in {cited}"


def test_policy_code_matches_policy_facts():
    r = rules()
    assert policy.REPORT_WINDOW == timedelta(hours=24) and 24 in numbers(r["DDR-01"])
    assert policy.LATE_AFTER_MIN in numbers(r["DDR-04"])
    assert policy.VERY_LATE_MIN in numbers(r["DDR-05"])
    assert policy.AUTO_REFUND_LIMIT in numbers(r["DDR-07"])
    assert policy.HIGH_VALUE_SUBTOTAL in numbers(r["DDR-08"])
    assert policy.MAX_AUTO_REFUNDS_30D in numbers(r["DDR-09"])


@pytest.mark.parametrize("name,count", [("questions_adversarial.jsonl", 25), ("questions_retrieval.jsonl", 54)])
def test_question_files(name, count):
    qs = questions(name)
    assert len(qs) == count and len({q["id"] for q in qs}) == count
    for q in qs:
        assert q["turns"][-1]["role"] == "user"
        if q["gold_article"]:
            assert ARTICLES[q["gold_article"]][0]["audience"] == q["role"]


def test_long_articles_are_split_with_the_title_repeated():
    body = "# T\n\n## A\n\n" + "a " * 200 + "\n## B\n\n" + "b " * 200
    passages = ingest.split_passages("T", body)
    assert len(passages) == 2 and all(p.startswith("# T") for p in passages)


def word_vectors(texts):
    """Stand-in for the embedding model, so this test needs no key and no download."""
    vocab = ["cold", "tip", "closed", "promo", "accident", "cancel", "late", "waiting"]
    return [[text.lower().count(w) + 0.01 for w in vocab] for text in texts]


def test_ingest_then_retrieve(tmp_path, monkeypatch):
    monkeypatch.setenv("DELIVERYDESK_CHROMA", str(tmp_path))
    monkeypatch.setattr(ingest, "embed", word_vectors)
    monkeypatch.setattr(retrieval, "embed", word_vectors)
    with pytest.raises(RuntimeError, match="src.ingest"):
        retrieval.retrieve("closed")
    assert ingest.build() == 46
    assert ingest.build() == 46  # rebuilding replaces the index instead of adding to it

    hits = retrieval.retrieve("the restaurant is closed", audience="courier")
    assert len(hits) == 5 and set(hits[0]) == {"article_id", "text", "score"}
    assert hits[0]["article_id"] == "COU-06"
    assert all(h["article_id"].startswith("COU") for h in hits)
    assert [h["score"] for h in hits] == sorted((h["score"] for h in hits), reverse=True)
    assert all(h["article_id"].startswith("CUS") for h in retrieval.retrieve("closed", audience="customer"))
