"""Live quotes from Zerodha Kite Connect.

Kite's terms do not allow showing its market data to the public, so this feed is for local,
personal use: the API refuses other machines while it is active, and ticks stay in memory.
Quotes only: nothing here can place an order.
"""

import json
import logging
import threading
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from kiteconnect import KiteConnect, KiteTicker
from kiteconnect.exceptions import KiteException, TokenException

from app.core.config import settings
from app.live.base import FeedUnavailable, Quote

log = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")
FRESH = timedelta(minutes=10)  # older than this means the market is shut or the feed stalled
LOGIN_WINDOW_S = 600


class KiteFeed:
    name = "kite"

    def __init__(self, client: KiteConnect | None = None, ticker=KiteTicker):
        if not (settings.kite_api_key and settings.kite_api_secret):
            raise RuntimeError("LIVE_FEED=kite needs KITE_API_KEY and KITE_API_SECRET in .env")
        self._kite = client or KiteConnect(api_key=settings.kite_api_key, timeout=7)
        self._ticker_class = ticker
        self._socket = None
        self._lock = threading.RLock()
        self._ticks: dict[int, tuple[float, dict]] = {}  # instrument token -> (received, tick)
        self._tokens: dict[str, int] = {}
        self._rest: dict[str, tuple[float, dict]] = {}
        self._login_started = 0.0
        self._connected = False
        self._session_file = settings.data_dir / "kite_session.json"
        self._restore()

    # --- login -----------------------------------------------------------------------------

    def begin_login(self) -> str:
        self._login_started = time.monotonic()
        return self._kite.login_url()

    def finish_login(self, request_token: str) -> None:
        """Accept a login only shortly after this app started one."""
        if not self._login_started or time.monotonic() - self._login_started > LOGIN_WINDOW_S:
            raise PermissionError("No Kite login is in progress. Start again from the app.")
        self._login_started = 0.0
        session = self._kite.generate_session(request_token, settings.kite_api_secret)
        self._session_file.parent.mkdir(parents=True, exist_ok=True)
        self._session_file.touch(mode=0o600)
        self._session_file.chmod(0o600)
        self._session_file.write_text(json.dumps({"access_token": session["access_token"]}))
        self._start(session["access_token"])

    def _restore(self) -> None:
        if self._session_file.exists():
            self._start(json.loads(self._session_file.read_text())["access_token"])

    def _start(self, access_token: str) -> None:
        with self._lock:
            self._kite.set_access_token(access_token)
            self._ticks.clear()
            self._rest.clear()
            if self._socket:
                self._socket.close()
            socket = self._ticker_class(settings.kite_api_key, access_token)
            socket.on_ticks = self._on_ticks
            socket.on_connect = self._on_connect
            socket.on_error = lambda _, code, reason: log.warning("Kite socket %s %s", code, reason)
            socket.connect(threaded=True)
            self._socket = socket
            self._connected = True

    def _expired(self) -> None:
        with self._lock:
            self._connected = False
            self._session_file.unlink(missing_ok=True)
            if self._socket:
                self._socket.close()
                self._socket = None

    # --- streaming -------------------------------------------------------------------------

    def _on_connect(self, socket, _response) -> None:
        tokens = list(self._tokens.values())
        if tokens:
            socket.subscribe(tokens)
            socket.set_mode(socket.MODE_FULL, tokens)

    def _on_ticks(self, _socket, ticks: list[dict]) -> None:
        now = time.monotonic()
        for tick in ticks:
            self._ticks[tick["instrument_token"]] = (now, tick)

    def _subscribe(self, symbol: str, token: int) -> None:
        with self._lock:
            if symbol in self._tokens:
                return
            self._tokens[symbol] = token
            if self._socket and self._socket.is_connected():
                self._socket.subscribe([token])
                self._socket.set_mode(self._socket.MODE_FULL, [token])

    # --- quotes ----------------------------------------------------------------------------

    def _fetch(self, symbol: str) -> dict:
        cached = self._rest.get(symbol)
        if cached and time.monotonic() - cached[0] < 2:
            return cached[1]
        key = f"NSE:{symbol}"
        try:
            found = self._kite.quote(key).get(key)
        except TokenException as exc:
            self._expired()
            raise FeedUnavailable("the daily Kite login has expired") from exc
        except (KiteException, OSError) as exc:
            raise FeedUnavailable(f"Kite did not respond ({type(exc).__name__})") from exc
        if not found:
            raise FeedUnavailable(f"Kite has no quote for {symbol}")
        self._rest[symbol] = (time.monotonic(), found)
        return found

    def quote(self, symbol: str) -> Quote:
        if not self._connected:
            raise FeedUnavailable("Kite is not connected; log in from the sidebar")
        received, tick = self._ticks.get(self._tokens.get(symbol, -1), (0.0, None))
        if tick is None or time.monotonic() - received > 10:
            tick = self._fetch(symbol)
            self._subscribe(symbol, tick["instrument_token"])
        # The socket and the REST API name some fields differently.
        stamp = (
            tick.get("exchange_timestamp") or tick.get("timestamp") or tick.get("last_trade_time")
        )
        if stamp is None:
            raise FeedUnavailable("Kite sent a price without a time")
        stamp = stamp.replace(tzinfo=IST) if stamp.tzinfo is None else stamp.astimezone(IST)
        live = datetime.now(IST) - stamp < FRESH
        ohlc, price = tick["ohlc"], tick["last_price"]
        before = ohlc.get("close")  # Kite's ohlc.close is the previous session's close
        return Quote(
            symbol, price, round((price / before - 1) * 100, 2) if before else None,
            ohlc.get("open"), ohlc.get("high"), ohlc.get("low"), before,
            tick.get("volume_traded", tick.get("volume")), f"{stamp:%Y-%m-%d %H:%M:%S}",
            "live" if live else "end_of_day", "Zerodha Kite Connect",
            None if live else "The market is not trading, so this is the last traded price.",
        )  # fmt: skip

    def state(self) -> dict:
        out = {"feed": self.name, "connected": self._connected, "simulated": False}
        if not self._connected:
            out["login_url"] = f"{settings.api_url}/api/v1/kite/login"
        return out
