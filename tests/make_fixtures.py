"""Refresh tests/fixtures/ui.json from the real tools: python -m tests.make_fixtures"""

import asyncio
import json
from pathlib import Path

from fastapi.testclient import TestClient
from mcp import Client

from app.main import app
from app.mcp_server import mcp

CALLS = [
    ("get_quote", {"symbol": "INFY"}),
    ("get_quote", {"symbol": "Nifty 50"}),
    ("get_history", {"symbol": "RELIANCE", "period": "1M"}),
    ("compare_stocks", {"symbols": ["TCS", "Nifty IT"], "period": "1M"}),
    ("market_overview", {}),
    ("screen_stocks", {"filters": [{"metric": "rsi14", "op": "<=", "value": 35}], "limit": 3}),
    ("recommend_stocks", {"profile": "aggressive", "count": 5}),
    ("backtest_strategy", {"profile": "balanced"}),
    ("search_documents", {"query": "subsidiary", "symbol": "RELIANCE", "limit": 2}),
    ("run_sql", {"sql": "SELECT symbol, close FROM daily ORDER BY date DESC, turnover_cr DESC LIMIT 2"}),
]  # fmt: skip


async def tools() -> list[dict]:
    async with Client(mcp) as client:
        out = []
        for name, args in CALLS:
            r = await client.call_tool(name, args)
            out.append({"type": "tool_result", "id": name, "name": name, "input": args,
                        "ok": not r.is_error, "result": json.loads(r.content[0].text)})  # fmt: skip
        return out


if __name__ == "__main__":
    results = asyncio.run(tools())
    with TestClient(app) as http:
        end = next(t for t in results if t["name"] == "get_history")["result"]
        names = ["RELIANCE", "TCS", "Nifty IT"]
        span = {"start": end["base_date"], "end": end["end_date"]}
        api = {
            "health": http.get("/api/v1/health").json(),
            "sectors": http.get("/api/v1/sectors").json(),
            "picks": http.get("/api/v1/picks", params={"profile": "balanced", "count": 10}).json(),
            "backtest": http.get("/api/v1/backtest").json(),
            "series": http.get("/api/v1/series", params={"name": names, **span}).json(),
            "quote": http.get("/api/v1/quote/INFY").json(),
        }
        api["backtest"]["curve"] = api["backtest"]["curve"][::12]
    target = Path(__file__).parent / "fixtures" / "ui.json"
    target.write_text(json.dumps({"tools": results, "api": api}, ensure_ascii=False, indent=1))
    print(f"wrote {target}")
