"""Hybrid search: keyword and vector rankings merged by reciprocal rank."""

from datetime import date

from app.db.db import cursor
from app.rag.index import embed_query

RRF_K = 60


def search(
    query: str,
    symbol: str | None = None,
    start: date | None = None,
    end: date | None = None,
    kind: str | None = None,
    limit: int = 6,
) -> list[dict]:
    """Best chunk per document, most relevant first."""
    limit = max(1, min(limit, 15))
    con = cursor()
    params = {
        "query": query, "vector": list(embed_query(query)), "symbol": symbol,
        "start": start, "end": end, "kind": kind, "limit": limit, "k": RRF_K,
    }  # fmt: skip
    result = con.execute(
        """
        WITH pool AS (
            SELECT c.chunk_id, c.doc_id, c.text, c.embedding
            FROM chunks c JOIN documents d USING (doc_id)
            WHERE ($symbol IS NULL OR list_contains(d.symbols, $symbol))
              AND ($start IS NULL OR d.published_at >= $start::DATE)
              AND ($end IS NULL OR d.published_at < $end::DATE + 1)
              AND ($kind IS NULL OR d.kind = $kind)
        ), vec AS (
            SELECT chunk_id, row_number() OVER (ORDER BY s DESC) AS r FROM (
                SELECT chunk_id, array_cosine_similarity(embedding, $vector::FLOAT[384]) AS s
                FROM pool ORDER BY s DESC LIMIT 60)
        ), kw AS (
            SELECT chunk_id, row_number() OVER (ORDER BY s DESC) AS r FROM (
                SELECT chunk_id, fts_main_chunks.match_bm25(chunk_id, $query) AS s FROM pool)
            WHERE s IS NOT NULL QUALIFY r <= 60
        ), merged AS (
            SELECT chunk_id, coalesce(1.0 / ($k + vec.r), 0) + coalesce(1.0 / ($k + kw.r), 0) AS score
            FROM vec FULL JOIN kw USING (chunk_id)
        )
        SELECT d.doc_id, d.kind, d.symbols, d.title, d.source, d.url,
               strftime(d.published_at, '%Y-%m-%d %H:%M') AS published_at,
               p.text, round(m.score, 5) AS score
        FROM merged m JOIN pool p USING (chunk_id) JOIN documents d ON d.doc_id = p.doc_id
        QUALIFY row_number() OVER (PARTITION BY d.doc_id ORDER BY m.score DESC) = 1
        ORDER BY m.score DESC, d.published_at DESC LIMIT $limit
        """,
        params,
    )
    names = [c[0] for c in result.description]
    return [dict(zip(names, row)) for row in result.fetchall()]
