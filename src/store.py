"""Stage 3 — embedding, vector store, and recency-aware retrieval.

Chunks from Stage 2 are embedded into a persisted Chroma collection. Retrieval is
semantic top-k plus metadata filters, because the questions this agent asks are not
purely semantic: "what was this person working on in their last 90 days" is a date
question, and "what does the official procedure say" is a document-type question.

Embeddings are computed locally (Chroma's bundled all-MiniLM-L6-v2). That keeps the
repo runnable offline with no second API key and makes eval numbers reproducible;
swapping in a hosted embedding model is a one-line change in `_embedding_fn`.

Run `python -m src.store --build` once, then `python -m src.store --query "..."`.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import chromadb
from chromadb.api.types import Documents, EmbeddingFunction, Embeddings
from chromadb.utils import embedding_functions

from .ingest import load_chunks

# Overridable so an experiment can build a scratch index — a different embedding
# model or chunking setting — without clobbering the one the demo runs from.
DB_DIR = Path(
    os.environ.get("KCA_DB_DIR", Path(__file__).resolve().parent.parent / "chroma_db")
)
COLLECTION = "knowledge_capture"


@dataclass
class Retrieved:
    chunk_id: str
    text: str
    metadata: dict
    distance: float

    @property
    def citation(self) -> str:
        """How this chunk gets referred to in a generated answer or SOP flag."""
        m = self.metadata
        if m["doc_type"] == "sop":
            return f"{m['sop_id']} § {m['section']}"
        return f"{m['source']} ({m['date']}) § {m['section']}"


class HashingEmbeddingFunction(EmbeddingFunction):
    """Deterministic lexical embedding — no model download, no network.

    Hashed bag-of-words, L2-normalised. Two purposes: it lets the index build in a
    sandboxed CI runner where model weights cannot be fetched, and it gives Stage 7
    a non-semantic baseline to measure the real embedding model against. Retrieval
    that only beats *this* by a little is not earning its keep.
    """

    DIM = 384

    def __init__(self) -> None:
        pass

    def __call__(self, input: Documents) -> Embeddings:
        import numpy as np

        out = []
        for doc in input:
            v = np.zeros(self.DIM, dtype=np.float32)
            for token in re.findall(r"[a-z0-9.]+", doc.lower()):
                v[hash_token(token) % self.DIM] += 1.0
            norm = np.linalg.norm(v)
            out.append((v / norm if norm else v).tolist())
        return out

    @staticmethod
    def name() -> str:
        return "kca_hashing"

    def get_config(self) -> dict:
        return {}

    @staticmethod
    def build_from_config(config: dict) -> "HashingEmbeddingFunction":
        return HashingEmbeddingFunction()


def hash_token(token: str) -> int:
    """Stable across processes — Python's builtin hash() is salted per run."""
    return int(hashlib.md5(token.encode()).hexdigest()[:8], 16)


def _embedding_fn():
    """Local MiniLM by default; the hashing baseline when weights are unavailable.

    Swap point: a hosted embedding model drops in here to trade cost for recall.
    Stage 7 measures whether that trade is actually worth it on this corpus.
    """
    if os.environ.get("KCA_EMBEDDINGS", "minilm") == "hash":
        return HashingEmbeddingFunction()
    return embedding_functions.DefaultEmbeddingFunction()


# ---------------------------------------------------------------------------
# Index
# ---------------------------------------------------------------------------


def build_index(reset: bool = True) -> chromadb.Collection:
    """Embed every chunk and persist the collection to `chroma_db/`."""
    chunks = load_chunks()
    client = chromadb.PersistentClient(path=str(DB_DIR))

    if reset:
        try:
            client.delete_collection(COLLECTION)
        except Exception:
            pass

    collection = client.get_or_create_collection(
        name=COLLECTION,
        embedding_function=_embedding_fn(),
        metadata={"hnsw:space": "cosine"},
    )
    collection.add(
        ids=[c.chunk_id for c in chunks],
        documents=[c.text for c in chunks],
        metadatas=[c.metadata for c in chunks],
    )
    return collection


def get_collection() -> chromadb.Collection:
    client = chromadb.PersistentClient(path=str(DB_DIR))
    return client.get_collection(name=COLLECTION, embedding_function=_embedding_fn())


# ---------------------------------------------------------------------------
# Retrieval
# ---------------------------------------------------------------------------


def departure_date(collection: chromadb.Collection | None = None) -> date:
    """The last day the departing person produced work.

    Recency windows are anchored here, not on wall-clock today. A handoff cares
    about "the 90 days before they left," and anchoring on today would silently
    empty the window as the calendar moves past the departure.
    """
    collection = collection or get_collection()
    rows = collection.get(where={"doc_type": "artifact"}, include=["metadatas"])
    latest = max(int(m["date_int"]) for m in rows["metadatas"])
    return date(latest // 10000, (latest // 100) % 100, latest % 100)


def _build_where(
    doc_type: str | None,
    window_days: int | None,
    as_of: date | None,
    artifact_type: str | None,
) -> dict | None:
    clauses: list[dict] = []

    if doc_type:
        clauses.append({"doc_type": doc_type})
    if artifact_type:
        clauses.append({"artifact_type": artifact_type})

    # SOPs are exempt from the recency window. They are effective-dated years back
    # by nature (this corpus: 2025), so applying a "last 90 days" filter to them
    # empties the SOP corpus and reconciliation silently has nothing to compare
    # against. The window is a statement about the person's work, not the rulebook.
    if window_days and doc_type != "sop":
        cutoff = (as_of or departure_date()) - timedelta(days=window_days)
        recent = {"date_int": {"$gte": int(cutoff.strftime("%Y%m%d"))}}
        clauses.append(recent if doc_type == "artifact" else {"$or": [{"doc_type": "sop"}, recent]})

    if not clauses:
        return None
    return clauses[0] if len(clauses) == 1 else {"$and": clauses}


def retrieve(
    query: str,
    k: int = 5,
    doc_type: str | None = None,
    window_days: int | None = None,
    as_of: date | None = None,
    artifact_type: str | None = None,
    collection: chromadb.Collection | None = None,
) -> list[Retrieved]:
    """Semantic top-k with metadata filters.

    `doc_type` matters most: reconciliation must pull the artifact side and the SOP
    side of a topic independently, or the two sides compete for the same k slots and
    a conflict can be invisible simply because one side lost the ranking.
    """
    collection = collection or get_collection()
    res = collection.query(
        query_texts=[query],
        n_results=k,
        where=_build_where(doc_type, window_days, as_of, artifact_type),
    )
    return [
        Retrieved(chunk_id=i, text=d, metadata=m, distance=dist)
        for i, d, m, dist in zip(
            res["ids"][0], res["documents"][0], res["metadatas"][0], res["distances"][0]
        )
    ]


def retrieve_both_sides(
    query: str, k: int = 4, window_days: int | None = None
) -> dict[str, list[Retrieved]]:
    """Paired retrieval: what the person did, and what the procedure says.

    This is the primitive SOP reconciliation is built on.
    """
    return {
        "artifacts": retrieve(query, k=k, doc_type="artifact", window_days=window_days),
        "sops": retrieve(query, k=k, doc_type="sop"),
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _show(label: str, hits: list[Retrieved]) -> None:
    print(f"\n--- {label} ({len(hits)} hits) ---")
    for h in hits:
        snippet = " ".join(h.text.split("\n\n")[1].split())[:96]
        print(f"  {h.distance:.3f}  {h.citation}")
        print(f"          {snippet}...")


def main() -> None:
    ap = argparse.ArgumentParser(description="Build or query the knowledge store.")
    ap.add_argument("--build", action="store_true", help="(re)build the index")
    ap.add_argument("--query", help="query text")
    ap.add_argument("--k", type=int, default=4)
    ap.add_argument("--doc-type", choices=["artifact", "sop"])
    ap.add_argument("--window", type=int, help="recency window in days")
    ap.add_argument("--both", action="store_true", help="paired artifact/SOP retrieval")
    args = ap.parse_args()

    if args.build:
        col = build_index()
        print(f"indexed {col.count()} chunks -> {DB_DIR}")
        print(f"departure date (recency anchor): {departure_date(col)}")

    if args.query:
        if args.both:
            for label, hits in retrieve_both_sides(
                args.query, k=args.k, window_days=args.window
            ).items():
                _show(label, hits)
        else:
            _show(
                f"query={args.query!r} doc_type={args.doc_type} window={args.window}",
                retrieve(
                    args.query, k=args.k, doc_type=args.doc_type, window_days=args.window
                ),
            )


if __name__ == "__main__":
    main()
