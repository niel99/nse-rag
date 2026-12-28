from app.ingest.filings import PDF_WORTHY, ROUTINE
from app.ingest.news import company_patterns, match_symbols
from app.rag.index import split

STOCKS = [("RELIANCE", "Reliance Industries Limited"), ("RPOWER", "Reliance Power Limited"),
          ("WIPRO", "Wipro Limited"), ("OIL", "Oil India Limited"), ("IRCTC", "Indian Railway Catering And Tourism Corporation Limited"),
          ("TRENT", "Trent Limited")]  # fmt: skip


def test_match_symbols():
    p = company_patterns(STOCKS)
    assert match_symbols("Wipro and IRCTC fall below their 200-DMA", p) == ["IRCTC", "WIPRO"]
    assert match_symbols("Reliance Industries hits a high", p) == ["RELIANCE"]
    assert match_symbols("Oil falls as talks progress on Brent current", p) == []
    assert "RPOWER" in match_symbols("Reliance Power raises funds", p)


def test_split_covers_text_and_terminates():
    text = ". ".join(f"Sentence number {i} about results" for i in range(300))
    pieces = split(text)
    assert all(len(p) <= 1200 for p in pieces) and len(pieces) > 5
    assert all(any(f"number {i} " in p for p in pieces) for i in range(300))
    assert split("short") == ["short"] and split("  ") == []
    assert len(split("x" * 5000)) > 3


def test_filing_filters():
    assert ROUTINE.search("Trading Window") and ROUTINE.search("Copy of Newspaper Publication")
    for category in ("Outcome of Board Meeting", "Press Release", "Acquisition"):
        assert not ROUTINE.search(category) and PDF_WORTHY.search(category)
