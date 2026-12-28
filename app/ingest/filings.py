"""Exchange filings: announcement text for the Nifty 500, PDF text for the Nifty 50."""

import io
import json
import logging
import re
from datetime import date, datetime, timedelta

import duckdb
import pandas as pd
from pypdf import PdfReader

from app.core.config import settings
from app.ingest.http import NotPublished, NseClient

logging.getLogger("pypdf").setLevel(logging.ERROR)

# Routine paperwork that never explains a price move and would crowd out search results.
ROUTINE = re.compile(
    r"trading window|newspaper|loss of share|loss/|duplicate|esop|esos|monitoring agency"
    r"|deviation|declaration of nav|certificate|investor complaints|book closure|closure of",
    re.IGNORECASE,
)
PDF_WORTHY = re.compile(
    r"outcome of board|press release|financial result|acquisition|order|contract|merger|scheme"
    r"|management|resignation|credit rating|commencement|capacity|agreement|business update"
    r"|material|rumour|clarification|litigation|general updates|^updates$",
    re.IGNORECASE,
)
MAX_PDF_BYTES = 4_000_000
MAX_PDF_PAGES = 12
MAX_PDF_CHARS = 20_000


def fetch(client: NseClient, start: date, end: date) -> None:
    """Cache raw announcements in fixed 7-day files covering the whole market."""
    folder = settings.raw_dir / "filings"
    folder.mkdir(parents=True, exist_ok=True)
    first = start - timedelta(days=start.weekday())
    while first <= end:
        last = first + timedelta(days=6)
        target = folder / f"{first:%Y-%m-%d}.json"
        if not (target.exists() and last < end - timedelta(days=2)):
            data = client.json(
                "corporate-announcements",
                {"index": "equities", "from_date": f"{first:%d-%m-%Y}",
                 "to_date": f"{min(last, end):%d-%m-%Y}"},
            )  # fmt: skip
            if not isinstance(data, list):
                raise RuntimeError(f"unexpected filings payload for {first}: {data!r:.200}")
            target.write_text(json.dumps(data))
            print(f"filings week of {first}: {len(data)}", flush=True)
        first += timedelta(days=7)


def load(con: duckdb.DuckDBPyConnection) -> int:
    wanted = {s for (s,) in con.execute("SELECT symbol FROM stocks WHERE in_nifty500").fetchall()}
    known = {
        i for (i,) in con.execute("SELECT doc_id FROM documents WHERE kind='filing'").fetchall()
    }
    out = {}
    for path in sorted((settings.raw_dir / "filings").glob("*.json")):
        for x in json.loads(path.read_text()):
            doc_id = f"filing-{x['seq_id']}"
            category = (x.get("desc") or "").strip()
            if x["symbol"] not in wanted or doc_id in known or ROUTINE.search(category):
                continue
            parts = [(x.get("voiceSummary") or "").strip(), (x.get("attchmntText") or "").strip()]
            body = "\n".join(dict.fromkeys(p for p in parts if p))
            if not body:
                continue
            out[doc_id] = (
                doc_id, "filing", [x["symbol"]], f"{x['sm_name']}: {category}", category,
                x.get("attchmntFile"), "NSE filing",
                datetime.strptime(x["sort_date"], "%Y-%m-%d %H:%M:%S"), body, False,
            )  # fmt: skip
    insert_documents(con, list(out.values()))
    return len(out)


def insert_documents(con: duckdb.DuckDBPyConnection, records: list[tuple]) -> None:
    if not records:
        return
    frame = pd.DataFrame(
        records,
        columns=["doc_id", "kind", "symbols", "title", "category", "url", "source",
                 "published_at", "body", "has_pdf_text"],
    )  # fmt: skip
    con.register("frame", frame)
    con.execute("INSERT OR IGNORE INTO documents BY NAME SELECT * FROM frame")
    con.unregister("frame")


def pdf_text(content: bytes) -> str:
    reader = PdfReader(io.BytesIO(content))
    text = "\n".join((page.extract_text() or "") for page in reader.pages[:MAX_PDF_PAGES])
    text = re.sub(r"[ \t]+", " ", text.replace("\x00", ""))
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()[:MAX_PDF_CHARS]


def _size_ok(url: str, sizes: dict[str, str]) -> bool:
    m = re.match(r"([\d.]+)\s*(KB|MB)", sizes.get(url, ""))
    return not m or float(m[1]) * (1e6 if m[2] == "MB" else 1e3) <= MAX_PDF_BYTES


def fetch_pdfs(client: NseClient, con: duckdb.DuckDBPyConnection, days: int = 90) -> dict:
    """Add attachment text for recent, substantive Nifty 50 filings."""
    folder = settings.raw_dir / "filing_text"
    folder.mkdir(parents=True, exist_ok=True)
    sizes = {}
    for path in sorted((settings.raw_dir / "filings").glob("*.json"))[-(days // 7 + 2) :]:
        sizes |= {x["attchmntFile"]: x.get("fileSize") or "" for x in json.loads(path.read_text())}
    todo = con.execute(
        """
        SELECT doc_id, category, url, body FROM documents
        WHERE kind = 'filing' AND NOT has_pdf_text AND url LIKE '%.pdf'
          AND published_at >= current_date - ?::INT
          AND symbols[1] IN (SELECT symbol FROM stocks WHERE in_nifty50)
        ORDER BY published_at DESC
        """,
        [days],
    ).fetchall()
    todo = [t for t in todo if PDF_WORTHY.search(t[1]) and _size_ok(t[2], sizes)]
    counts = {"added": 0, "no_text": 0, "failed": 0}
    print(f"{len(todo)} PDFs to read", flush=True)
    for n, (doc_id, _, url, body) in enumerate(todo, 1):
        cached = folder / f"{doc_id}.txt"
        try:
            if not cached.exists():
                cached.write_text(pdf_text(client.get(url).content))
            text = cached.read_text()
        except NotPublished:
            counts["failed"] += 1
            continue
        except Exception as exc:  # malformed PDFs are common; report and move on
            counts["failed"] += 1
            print(f"FAILED {url}: {exc!r:.150}", flush=True)
            continue
        if len(text) < 200:  # scanned image
            counts["no_text"] += 1
            continue
        con.execute(
            "UPDATE documents SET body = ?, has_pdf_text = TRUE WHERE doc_id = ?",
            [f"{body}\n\n{text}", doc_id],
        )
        con.execute("DELETE FROM chunks WHERE doc_id = ?", [doc_id])
        counts["added"] += 1
        if n % 100 == 0:
            print(f"{n}/{len(todo)} {counts}", flush=True)
    return counts
