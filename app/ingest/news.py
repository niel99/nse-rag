"""Market news from publisher RSS: headline, summary and link only, never full articles."""

import hashlib
import html
import re
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import duckdb
import feedparser

from app.ingest.filings import insert_documents

FEEDS = {
    "Economic Times": "https://economictimes.indiatimes.com/markets/stocks/rssfeeds/2146842.cms",
    "Mint": "https://www.livemint.com/rss/markets",
    "Business Standard": "https://www.business-standard.com/rss/markets-106.rss",
}
IST = ZoneInfo("Asia/Kolkata")
SUFFIX = re.compile(
    r"\b(limited|ltd|corporation|company|co|industries|enterprises|\(india\)|india|of|the)\b\.?",
    re.IGNORECASE,
)
# Company names or tickers that are also ordinary words in market headlines.
AMBIGUOUS = {"trent", "ideal", "global", "standard", "national", "general", "central", "bank",
             "power", "oil", "gail", "force", "page", "star", "action", "delta", "indian",
             "united", "motherson", "tata", "bajaj", "adani", "best", "gold", "focus", "bse"}  # fmt: skip


def company_patterns(stocks: list[tuple[str, str]]) -> list[tuple[re.Pattern, str]]:
    """Regexes that recognise a company in a headline by ticker or short name."""
    out = []
    for symbol, name in stocks:
        names = set()
        full = re.sub(r"\s+(limited|ltd\.?)$", "", name.strip(), flags=re.IGNORECASE)
        short = " ".join(SUFFIX.sub(" ", name).replace(".", " ").split())
        for n in (full, short):
            if len(n) >= 4 and n.lower() not in AMBIGUOUS:
                names.add(re.escape(n))
        if names:
            pattern = rf"(?<![\w-])(?:{'|'.join(sorted(names, key=len, reverse=True))})(?![\w-])"
            out.append((re.compile(pattern, re.IGNORECASE), symbol))
        if len(symbol) >= 3 and symbol.lower() not in AMBIGUOUS:
            out.append((re.compile(rf"(?<![\w&-]){re.escape(symbol)}(?![\w&-])"), symbol))
    return out


def match_symbols(text: str, patterns: list[tuple[re.Pattern, str]]) -> list[str]:
    return sorted({symbol for pattern, symbol in patterns if pattern.search(text)})


def _clean(text: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text or "")).split())


def load(con: duckdb.DuckDBPyConnection) -> dict[str, int]:
    patterns = company_patterns(
        con.execute("SELECT symbol, name FROM stocks WHERE in_nifty500").fetchall()
    )
    known = {i for (i,) in con.execute("SELECT doc_id FROM documents WHERE kind='news'").fetchall()}
    added = {}
    for source, url in FEEDS.items():
        feed = feedparser.parse(url, agent="Mozilla/5.0")
        if not feed.entries:
            raise RuntimeError(f"{source} feed returned nothing: {feed.get('bozo_exception')}")
        records = []
        for e in feed.entries:
            doc_id = "news-" + hashlib.sha1(e.link.encode()).hexdigest()[:16]
            if doc_id in known or not e.get("published_parsed"):
                continue
            title, summary = _clean(e.title), _clean(e.get("summary", ""))
            published = datetime(*e.published_parsed[:6], tzinfo=UTC).astimezone(IST)
            records.append(
                (doc_id, "news", match_symbols(f"{title}. {summary}", patterns), title, "News",
                 e.link, source, published.replace(tzinfo=None), summary or title, False)
            )  # fmt: skip
        insert_documents(con, records)
        added[source] = len(records)
    return added
