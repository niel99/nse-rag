"""Slow-changing NSE lists and corporate actions, cached under data/raw."""

import json
from datetime import date, timedelta

from app.core.config import settings
from app.ingest.http import ARCHIVES, NseClient

LISTS = {
    "equity_list.csv": f"{ARCHIVES}/content/equities/EQUITY_L.csv",
    "etf_list.csv": f"{ARCHIVES}/content/equities/eq_etfseclist.csv",
    "symbol_changes.csv": f"{ARCHIVES}/content/equities/symbolchange.csv",
    "nifty500.csv": f"{ARCHIVES}/content/indices/ind_nifty500list.csv",
    "nifty50.csv": f"{ARCHIVES}/content/indices/ind_nifty50list.csv",
}


def fetch_lists(client: NseClient) -> None:
    folder = settings.raw_dir / "lists"
    folder.mkdir(parents=True, exist_ok=True)
    for name, url in LISTS.items():
        content = client.get(url).content
        if content.lstrip()[:1] == b"<":
            raise RuntimeError(f"NSE returned a web page instead of {name}")
        (folder / name).write_bytes(content.decode("utf-8-sig", errors="replace").encode())
        print(f"saved {name}", flush=True)


def _quarters(start: date, end: date):
    day = date(start.year, 3 * ((start.month - 1) // 3) + 1, 1)
    while day <= end:
        following = date(day.year + (day.month == 10), (day.month + 2) % 12 + 1, 1)
        yield day, following - timedelta(days=1)
        day = following


def fetch_corporate_actions(client: NseClient, start: date, end: date) -> None:
    folder = settings.raw_dir / "corporate_actions"
    folder.mkdir(parents=True, exist_ok=True)
    for board in ("equities", "sme"):
        for first, last in _quarters(start, end):
            target = folder / f"{board}_{first:%Y-%m}.json"
            settled = last < end - timedelta(days=30)
            if settled and target.exists():
                continue
            data = client.json(
                "corporates-corporateActions",
                {"index": board, "from_date": f"{first:%d-%m-%Y}", "to_date": f"{last:%d-%m-%Y}"},
            )
            if not isinstance(data, list):
                raise RuntimeError(
                    f"unexpected corporate actions payload for {first}: {data!r:.200}"
                )
            target.write_text(json.dumps(data))
            print(f"saved {target.name}: {len(data)}", flush=True)
