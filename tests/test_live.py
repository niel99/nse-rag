from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from kiteconnect.exceptions import TokenException

from app.core.config import settings
from app.live import base, kite, replay
from app.live.base import FeedUnavailable
from app.main import app

EOD = {"symbol": "INFY", "date": "2026-12-24", "open": 100.0, "high": 110.0, "low": 95.0,
       "close": 105.0, "volume": 1000, "previous_close": 102.0, "change_pct": 2.94}  # fmt: skip


class FakeSocket:
    MODE_FULL = "full"

    def __init__(self, *_):
        self.subscribed = []

    def connect(self, threaded): ...
    def close(self): ...
    def is_connected(self):
        return True

    def subscribe(self, tokens):
        self.subscribed += tokens

    def set_mode(self, *_): ...


class FakeKite:
    def __init__(self):
        self.calls, self.fail, self.at = 0, None, datetime.now(kite.IST).replace(tzinfo=None)

    def login_url(self):
        return "https://kite.example/login"

    def generate_session(self, request_token, secret):
        assert secret == "s3cret"
        return {"access_token": "tok"}

    def set_access_token(self, _): ...

    def quote(self, key):
        self.calls += 1
        if self.fail:
            raise self.fail
        return {key: {"instrument_token": 7, "last_price": 120.0, "volume": 5, "timestamp": self.at,
                      "ohlc": {"open": 101, "high": 121, "low": 99, "close": 100}}}  # fmt: skip


@pytest.fixture
def feed(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "kite_api_key", "key")
    monkeypatch.setattr(settings, "kite_api_secret", "s3cret")
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(base.queries, "last_close", lambda _: dict(EOD))
    f = kite.KiteFeed(client=FakeKite(), ticker=FakeSocket)
    monkeypatch.setattr(base, "_feed", f)
    return f


def login(feed):
    feed.begin_login()
    feed.finish_login("request-token")


def test_without_login_falls_back_to_dated_last_close(feed):
    q = base.get_quote("INFY")
    assert (q["status"], q["is_live"], q["price"], q["as_of"]) == (
        "end_of_day",
        False,
        105.0,
        "2026-12-24",
    )
    assert "not connected" in q["note"] and feed.state()["login_url"]


def test_login_then_rest_then_socket(feed, tmp_path):
    with pytest.raises(PermissionError):
        feed.finish_login("unsolicited-token")
    login(feed)
    assert (tmp_path / "kite_session.json").stat().st_mode & 0o777 == 0o600
    q = base.get_quote("INFY")
    assert q["is_live"] and q["price"] == 120.0 and q["change_pct"] == 20.0
    assert feed._socket.subscribed == [7]
    now = datetime.now(kite.IST).replace(tzinfo=None)
    feed._on_ticks(None, [{"instrument_token": 7, "last_price": 90.0, "volume_traded": 9,
                           "exchange_timestamp": now, "ohlc": {"close": 100}}])  # fmt: skip
    q = base.get_quote("INFY")
    assert q["price"] == 90.0 and q["volume"] == 9 and feed._kite.calls == 1


def test_old_price_is_never_called_live(feed):
    login(feed)
    feed._kite.at -= timedelta(hours=3)
    q = base.get_quote("INFY")
    assert q["status"] == "end_of_day" and not q["is_live"]


def test_expired_session_falls_back_and_asks_for_login(feed, tmp_path):
    login(feed)
    feed._kite.fail = TokenException("expired")
    assert "expired" in base.get_quote("INFY")["note"]
    assert not feed.state()["connected"] and not (tmp_path / "kite_session.json").exists()


def test_replay_stays_inside_the_real_range_and_is_labelled(monkeypatch):
    prices = [replay.path(100, 110, 95, 105, t / 500, 1.3) for t in range(501)]
    assert min(prices) >= 95 and max(prices) <= 110
    assert prices[0] == pytest.approx(100, abs=0.1) and prices[-1] == pytest.approx(105, abs=0.1)
    monkeypatch.setattr(base.queries, "last_close", lambda _: dict(EOD))
    monkeypatch.setattr(base, "_feed", replay.ReplayFeed())
    q = base.get_quote("INFY")
    assert q["status"] == "simulated" and not q["is_live"]
    assert q["last_real_close"] == {"date": "2026-12-24", "close": 105.0}


def test_unknown_symbol_raises(monkeypatch):
    def missing(_):
        raise ValueError("No prices stored for ZZZ")

    monkeypatch.setattr(base.queries, "last_close", missing)
    with pytest.raises(FeedUnavailable):
        replay.ReplayFeed().quote("ZZZ")


def test_kite_data_is_refused_to_other_machines(feed, monkeypatch):
    monkeypatch.setattr(settings, "live_feed", "kite")
    remote = TestClient(app, client=("10.0.0.9", 1))
    assert remote.get("/api/v1/quote/INFY").status_code == 403
    local = TestClient(app, client=("127.0.0.1", 1))
    assert local.get("/api/v1/quote/INFY").status_code == 200
    assert (
        local.get("/api/v1/quote/INFY", headers={"x-forwarded-for": "8.8.8.8"}).status_code == 403
    )
