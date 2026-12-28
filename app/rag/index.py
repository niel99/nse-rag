"""Split documents into chunks, embed them locally and build the keyword index."""

from functools import lru_cache

import duckdb
import numpy as np
import pandas as pd

MODEL = "BAAI/bge-small-en-v1.5"
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "
CHUNK_CHARS = 1200
OVERLAP = 150


@lru_cache(maxsize=1)
def _model():
    from fastembed import TextEmbedding

    return TextEmbedding(MODEL)


def embed(texts: list[str]) -> np.ndarray:
    return np.array(list(_model().embed(texts, batch_size=64)), dtype=np.float32)


@lru_cache(maxsize=512)
def embed_query(text: str) -> tuple[float, ...]:
    return tuple(float(x) for x in embed([QUERY_PREFIX + text])[0])


def split(text: str, size: int = CHUNK_CHARS, overlap: int = OVERLAP) -> list[str]:
    """Cut near sentence or line ends, with a little overlap."""
    chunks, start = [], 0
    text = text.strip()
    while start < len(text):
        end = min(start + size, len(text))
        if end < len(text):
            cut = max(text.rfind(mark, start + size // 2, end) for mark in ("\n", ". "))
            end = cut + 1 if cut > 0 else end
        piece = text[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return chunks


def index_new(con: duckdb.DuckDBPyConnection, batch: int = 2000) -> int:
    """Chunk and embed documents that have no chunks yet, then refresh keyword search."""
    total = 0
    while True:
        docs = con.execute(
            """
            SELECT doc_id, title, published_at::DATE, body FROM documents
            WHERE doc_id NOT IN (SELECT doc_id FROM chunks)
            ORDER BY published_at DESC LIMIT ?
            """,
            [batch],
        ).fetchall()
        if not docs:
            break
        out = [
            (f"{doc_id}#{i}", doc_id, i, f"{title} ({day})\n{piece}")
            for doc_id, title, day, body in docs
            for i, piece in enumerate(split(body))
        ]
        frame = pd.DataFrame(out, columns=["chunk_id", "doc_id", "seq", "text"])
        frame["embedding"] = list(embed(frame["text"].tolist()))
        con.register("frame", frame)
        con.execute(
            "INSERT INTO chunks SELECT chunk_id, doc_id, seq, text, embedding::FLOAT[384] FROM frame"
        )
        con.unregister("frame")
        total += len(out)
        print(f"indexed {total} chunks", flush=True)
    con.execute("INSTALL fts; LOAD fts")
    con.execute("PRAGMA create_fts_index('chunks', 'chunk_id', 'text', overwrite=1)")
    return total
