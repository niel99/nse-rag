"""Simulated ticks for demos: a made-up path through the last session's real price range."""

import hashlib
import itertools
import math
from datetime import datetime
from zoneinfo import ZoneInfo

from app.live.base import FeedUnavailable, Quote
from app.market import queries

IST = ZoneInfo("Asia/Kolkata")
CYCLE_S = 1800  # one session replays every 30 minutes


def path(open_: float, high: float, low: float, close: float, t: float, seed: float) -> float:
    """Price at fraction t of the session: open, both extremes, close, with a small wobble."""
    first, second = (low, high) if close >= open_ else (high, low)
    marks = [(0.0, open_), (0.3, first), (0.75, second), (1.0, close)]
    for (t0, p0), (t1, p1) in itertools.pairwise(marks):
        if t <= t1:
            price = p0 + (p1 - p0) * (t - t0) / (t1 - t0)
            break
    wobble = 0.04 * (high - low) * math.sin(40 * t + seed) * math.sin(math.pi * t)
    return min(high, max(low, price + wobble))


class ReplayFeed:
    name = "replay"

    def quote(self, symbol: str) -> Quote:
        try:
            c = queries.last_close(symbol)
        except ValueError as exc:
            raise FeedUnavailable(str(exc)) from exc
        now = datetime.now(IST)
        t = (now.timestamp() % CYCLE_S) / CYCLE_S
        seed = int(hashlib.sha1(symbol.encode()).hexdigest()[:6], 16) % 628 / 100
        price = round(path(c["open"], c["high"], c["low"], c["close"], t, seed), 2)
        before = c["previous_close"]
        return Quote(
            symbol, price, round((price / before - 1) * 100, 2) if before else None,
            c["open"], c["high"], c["low"], before, int((c["volume"] or 0) * t),
            f"{now:%Y-%m-%d %H:%M:%S}", "simulated", f"Simulated from the {c['date']} session",
            "Not a real price. Generated for the demo from the last session's range.",
        )  # fmt: skip

    def state(self) -> dict:
        return {"feed": self.name, "connected": True, "simulated": True}
