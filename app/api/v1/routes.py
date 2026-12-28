"""HTTP API used by the Streamlit app."""

import json
from datetime import date
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse
from kiteconnect.exceptions import KiteException
from pydantic import BaseModel, Field

from app.agent import loop
from app.algos.backtest import backtest
from app.algos.recommend import recommend
from app.db.db import rows
from app.live import base as live
from app.market import queries

router = APIRouter(prefix="/api/v1")
Profile = Literal["conservative", "balanced", "aggressive"]


class ChatRequest(BaseModel):
    session_id: str = Field(min_length=8, max_length=64)
    question: str = Field(min_length=1, max_length=4000)


@router.post("/chat")
async def chat(request: ChatRequest) -> StreamingResponse:
    async def events():
        async for event in loop.answer(request.session_id, request.question.strip()):
            yield f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"

    return StreamingResponse(
        events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"}
    )


@router.delete("/chat/{session_id}", status_code=204)
async def forget(session_id: str) -> None:
    loop.forget(session_id)


@router.get("/health")
def health() -> dict:
    counts = rows(
        "SELECT (SELECT max(date)::VARCHAR FROM daily) AS latest_session, "
        "(SELECT count(DISTINCT symbol) FROM daily) AS stocks, "
        "(SELECT count(*) FROM documents) AS documents, "
        "(SELECT max(published_at)::VARCHAR FROM documents) AS latest_document"
    )[0]
    return {"status": "ok", **counts, "live": live.feed().state()}


@router.get("/quote/{symbol}")
def quote(symbol: str) -> dict:
    try:
        return live.get_quote(symbol)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.get("/series")
def series(
    name: list[str] = Query(min_length=1, max_length=8), start: date = Query(), end: date = Query()
) -> dict:
    """Daily bars for charts."""
    out = {}
    for n in name:
        try:
            item = queries.require(n)
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from exc
        df = queries.series(item, start, end)
        out[item["symbol"]] = {
            "date": [f"{d:%Y-%m-%d}" for d in df["date"]],
            **{c: [None if v != v else round(v, 2) for v in df[c]]
               for c in ("open", "high", "low", "close", "volume")},
        }  # fmt: skip
    return out


@router.get("/picks")
def picks(profile: Profile = "balanced", count: int = Query(5, ge=1, le=20),
          sector: str | None = None) -> dict:  # fmt: skip
    try:
        return recommend(profile, count, sector)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/backtest")
def run_backtest(profile: Profile = "balanced", stocks_held: int = Query(15, ge=5, le=30)) -> dict:
    return backtest(profile, stocks_held)


def _kite():
    feed = live.feed()
    if feed.name != "kite":
        raise HTTPException(404, "Kite is not enabled. Set LIVE_FEED=kite in .env.")
    return feed


@router.get("/kite/login")
def kite_login() -> RedirectResponse:
    return RedirectResponse(_kite().begin_login())


@router.get("/kite/callback")
def kite_callback(request_token: str = Query(min_length=8, max_length=128)) -> HTMLResponse:
    """Register this address as the redirect URL of your Kite Connect app."""
    try:
        _kite().finish_login(request_token)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except KiteException as exc:
        raise HTTPException(502, "Kite rejected the login. Please try again.") from exc
    return HTMLResponse("<p>Kite is connected. You can close this tab and return to the app.</p>")


@router.get("/sectors")
def sectors() -> list[str]:
    return [r["sector"] for r in rows(
        "SELECT DISTINCT sector FROM stocks WHERE sector IS NOT NULL ORDER BY 1")]  # fmt: skip
