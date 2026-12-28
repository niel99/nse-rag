-- Market data is rebuilt from data/raw by `nse build`; text data accumulates.

CREATE TABLE IF NOT EXISTS documents (
    doc_id       VARCHAR PRIMARY KEY,
    kind         VARCHAR NOT NULL,          -- filing | news
    symbols      VARCHAR[] NOT NULL,        -- empty when no company was matched
    title        VARCHAR NOT NULL,
    category     VARCHAR,
    url          VARCHAR,
    source       VARCHAR NOT NULL,
    published_at TIMESTAMP NOT NULL,
    body         VARCHAR NOT NULL,
    has_pdf_text BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE TABLE IF NOT EXISTS chunks (
    chunk_id  VARCHAR PRIMARY KEY,
    doc_id    VARCHAR NOT NULL,
    seq       INTEGER NOT NULL,
    text      VARCHAR NOT NULL,
    embedding FLOAT[384]
);
