"""FastAPI application: the API, plus the MCP server at /mcp."""

import logging
from contextlib import asynccontextmanager

import anyio
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.algos.factors import current
from app.api.v1.routes import router
from app.core.config import settings
from app.mcp_server import mcp
from app.rag.index import embed_query

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx2").setLevel(logging.WARNING)

mcp_app = mcp.streamable_http_app(streamable_http_path="/", stateless_http=True)


def _warm_up() -> None:
    """Load prices and the embedding model now, so the first question isn't slow."""
    current()
    embed_query("warm up")


@asynccontextmanager
async def lifespan(app: FastAPI):
    await anyio.to_thread.run_sync(_warm_up)
    async with mcp.session_manager.run():
        yield


app = FastAPI(title="NSE Stock Assistant", lifespan=lifespan)
app.include_router(router)


@app.middleware("http")
async def keep_kite_data_local(request: Request, call_next):
    """Kite's terms forbid public display, so serve only this machine while it is the feed."""
    host = request.client.host if request.client else ""
    proxied = "x-forwarded-for" in request.headers or "forwarded" in request.headers
    if settings.live_feed == "kite" and (proxied or host not in ("127.0.0.1", "::1")):
        return JSONResponse(
            {"detail": "Kite data is for local use only. Use LIVE_FEED=replay."}, 403
        )
    return await call_next(request)


app.mount("/mcp", mcp_app)
