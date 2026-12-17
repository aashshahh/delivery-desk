"""Build the ChromaDB index from data/articles/*.md. Run it once, and again whenever an article changes.

Run: uv run --env-file .env python -m src.ingest
Set DELIVERYDESK_EMBEDDINGS=local to embed with MiniLM on your own machine instead of OpenAI (no key needed).
"""
import os
from pathlib import Path

import chromadb
from chromadb.utils.embedding_functions import DefaultEmbeddingFunction
from openai import OpenAI

ROOT = Path(__file__).resolve().parent.parent
ARTICLES = ROOT / "data" / "articles"
MAX_WORDS = 250


def backend():
    """"openai" (text-embedding-3-small) or "local" (all-MiniLM-L6-v2)."""
    return os.environ.get("DELIVERYDESK_EMBEDDINGS") or "openai"


def embed(texts):
    if backend() == "local":
        return DefaultEmbeddingFunction()(texts)
    response = OpenAI().embeddings.create(model="text-embedding-3-small", input=texts)
    return [d.embedding for d in response.data]


def open_db():
    return chromadb.PersistentClient(path=os.environ.get("DELIVERYDESK_CHROMA", str(ROOT / "chroma")))


def collection_name():
    # One collection per embedding model, because vectors from different models can't be compared.
    return f"articles-{backend()}"


def load_article(path):
    """Return (header fields as a dict, article text) for one markdown file."""
    _, header, body = path.read_text(encoding="utf-8").split("---\n", 2)
    return dict(line.split(": ", 1) for line in header.strip().splitlines()), body.strip()


def split_passages(title, body):
    """Split at the ## headings, then join neighbouring sections while they fit in MAX_WORDS."""
    intro, *sections = body.split("\n## ")
    passages = [intro]
    for section in sections:
        joined = passages[-1] + "\n## " + section
        if len(joined.split()) <= MAX_WORDS:
            passages[-1] = joined
        else:
            passages.append(f"# {title}\n\n## {section}")  # repeat the title so the passage makes sense alone
    return passages


def build():
    ids, texts, metadatas = [], [], []
    for path in sorted(ARTICLES.glob("*.md")):
        meta, body = load_article(path)
        for n, passage in enumerate(split_passages(meta["title"], body)):
            ids.append(f"{meta['id']}#{n}")
            texts.append(passage)
            metadatas.append({"article_id": meta["id"], "audience": meta["audience"]})
    vectors = embed(texts)  # embed before deleting, so a failed API call leaves the old index in place

    db, name = open_db(), collection_name()
    if name in [c.name for c in db.list_collections()]:
        db.delete_collection(name)  # start clean so deleted or renamed articles don't stay behind
    collection = db.create_collection(name, embedding_function=None, configuration={"hnsw": {"space": "cosine"}})
    collection.add(ids=ids, documents=texts, embeddings=vectors, metadatas=metadatas)
    return len(texts)


if __name__ == "__main__":
    print(f"indexed {build()} passages into {collection_name()}")
