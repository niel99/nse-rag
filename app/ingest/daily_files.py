"""Download NSE's daily price and index files into data/raw, resumably.

On a weekday holiday NSE serves the *previous* session's price file under the
holiday's name with HTTP 200, so the date inside the file decides what it is.
"""

import csv
import gzip
import io
from collections.abc import Iterable
from datetime import date, datetime, timedelta
from pathlib import Path

import openpyxl

from app.core.config import settings
from app.ingest.http import ARCHIVES, NotPublished, NseClient

KINDS = {
    "prices": (
        lambda d: f"{ARCHIVES}/products/content/sec_bhavdata_full_{d:%d%m%Y}.csv",
        "DATE1",
        "%d-%b-%Y",
    ),
    "indices": (
        lambda d: f"{ARCHIVES}/content/indices/ind_close_all_{d:%d%m%Y}.csv",
        "Index Date",
        "%d-%m-%Y",
    ),
}


def path_for(kind: str, day: date) -> Path:
    return settings.raw_dir / kind / f"{day:%Y}" / f"{day:%Y-%m-%d}.csv.gz"


def _closed_marker(kind: str, day: date) -> Path:
    return settings.raw_dir / kind / f"{day:%Y}" / f"{day:%Y-%m-%d}.closed"


def _as_csv(content: bytes, date_format: str) -> str:
    """NSE has published an Excel workbook under a .csv name (8 Aug 2022)."""
    if not content.startswith(b"PK"):
        return content.decode("utf-8-sig", errors="replace")
    sheet = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True).active
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    for row in sheet.iter_rows(values_only=True):
        if any(v is not None for v in row):
            writer.writerow(f"{v:{date_format}}" if isinstance(v, datetime) else v for v in row)
    return out.getvalue()


def session_date(kind: str, text: str) -> date:
    _, column, fmt = KINDS[kind]
    reader = csv.reader(io.StringIO(text), skipinitialspace=True)
    header = [h.strip() for h in next(reader)]
    if column not in header:
        raise ValueError(f"unexpected {kind} header: {header[:5]}")
    return datetime.strptime(next(reader)[header.index(column)].strip(), fmt).date()


def fetch_day(client: NseClient, kind: str, day: date) -> str:
    """Return 'cached', 'saved' or 'closed'."""
    target, marker = path_for(kind, day), _closed_marker(kind, day)
    if target.exists():
        return "cached"
    if marker.exists():
        return "closed"
    try:
        text = _as_csv(client.get(KINDS[kind][0](day)).content, KINDS[kind][2])
        open_day = session_date(kind, text) == day
    except NotPublished:
        open_day = False
    target.parent.mkdir(parents=True, exist_ok=True)
    if not open_day:
        # A recent file may simply not be out yet; only remember older gaps.
        if day < date.today() - timedelta(days=3):
            marker.touch()
        return "closed"
    partial = target.with_suffix(".part")
    partial.write_bytes(gzip.compress(text.encode()))
    partial.replace(target)
    return "saved"


def weekdays(start: date, end: date) -> list[date]:
    """Newest first, so an interrupted backfill leaves the useful end complete."""
    days = (end - start).days
    return [d for i in range(days + 1) if (d := end - timedelta(days=i)).weekday() < 5]


def download(client: NseClient, days: Iterable[date], kinds=tuple(KINDS)) -> dict[str, int]:
    days = list(days)
    counts = {"cached": 0, "saved": 0, "closed": 0, "failed": 0}
    for n, day in enumerate(days, 1):
        for kind in kinds:
            try:
                counts[fetch_day(client, kind, day)] += 1
            except Exception as exc:  # keep going; report every failure
                counts["failed"] += 1
                print(f"FAILED {kind} {day}: {exc}", flush=True)
        if n % 50 == 0 or n == len(days):
            print(f"{n}/{len(days)} days, at {day}: {counts}", flush=True)
    return counts
