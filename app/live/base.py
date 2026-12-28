"""Live quotes behind one interface, so the app works with or without a broker."""

from dataclasses import asdict, dataclass
from typing import Literal, Protocol

from app.core.config import settings
from app.market import queries

Status = Literal["live", "simulated", "end_of_day"]


@dataclass
class Quote:
    symbol: str
    price: float
    change_pct: float | None
    open: float | None
    high: float | None
    low: float | None
    previous_close: float | None
    volume: int | None
    time: str
    status: Status
    source: str
    note: str | None = None


class LiveFeed(Protocol):
    name: str

    def quote(self, symbol: str) -> Quote: ...

    def state(self) -> dict: ...


class FeedUnavailable(Exception):
    pass


_feed: LiveFeed | None = None


def feed() -> LiveFeed:
    global _feed
    if _feed is None:
        if settings.live_feed == "kite":
            from app.live.kite import KiteFeed

            _feed = KiteFeed()
        else:
            from app.live.replay import ReplayFeed

            _feed = ReplayFeed()
    return _feed


def end_of_day(symbol: str, note: str | None = None) -> Quote:
    c = queries.last_close(symbol)
    return Quote(
        symbol, c["close"], c.get("change_pct"), c["open"], c["high"], c["low"],
        c["previous_close"], int(c["volume"] or 0), c["date"], "end_of_day",
        "NSE end-of-day file", note,
    )  # fmt: skip


def get_quote(symbol: str) -> dict:
    """A live or simulated quote, else the last close; the status always says which."""
    try:
        q = feed().quote(symbol)
    except FeedUnavailable as exc:
        q = end_of_day(symbol, f"Live price unavailable: {exc}")
    out = asdict(q)
    out |= {"as_of": q.time, "is_live": q.status == "live"}
    if q.status == "simulated":
        out["last_real_close"] = {k: queries.last_close(symbol)[k] for k in ("date", "close")}
    return out
