"""Find the help-article passages closest to a question. Build the index first with `python -m src.ingest`.

Try it: uv run --env-file .env python -m src.retrieval "my fries were missing"
"""
import sys

from src.ingest import collection_name, embed, open_db


def retrieve(question: str, k: int = 5, audience: str | None = None) -> list[dict]:
    """Return up to k passages as {"article_id", "text", "score"}, best first (score is cosine similarity).

    audience "customer" or "courier" hides the other role's articles; None searches everything.
    """
    db, name = open_db(), collection_name()
    if name not in [c.name for c in db.list_collections()]:
        raise RuntimeError(f"No '{name}' index yet. Run: uv run --env-file .env python -m src.ingest")
    found = db.get_collection(name, embedding_function=None).query(
        query_embeddings=embed([question]), n_results=k, where={"audience": audience} if audience else None)
    return [
        {"article_id": meta["article_id"], "text": text, "score": round(1 - distance, 3)}
        for meta, text, distance in zip(found["metadatas"][0], found["documents"][0], found["distances"][0])
    ]


if __name__ == "__main__":
    for p in retrieve(" ".join(sys.argv[1:]) or "my fries were missing"):
        print(p["score"], p["article_id"], p["text"].splitlines()[0])
