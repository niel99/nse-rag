"""Ask the real model the questions and grade the answers. Costs money: needs --yes.

python -m evals.run --yes [--limit 5]
"""

import argparse
import asyncio
import json
import re
import time
import uuid

from app.agent import loop
from app.core.config import settings
from app.db.db import rows
from evals.questions import QUESTIONS, Q

PRICE = {"input": 2.0, "output": 10.0, "cache_read": 0.10, "cache_write": 2.5}  # $/M tokens
CITATION = re.compile(r"\[\[([\w#-]+)\]\]")


def numbers(text: str) -> list[float]:
    found = re.findall(r"(?<![\w.])[-−]?\d[\d,]*(?:\.\d+)?", text)
    return [float(n.replace(",", "").replace("−", "-")) for n in found]


def states(text: str, value: float) -> bool:
    """The value appears, allowing rounding to 1 decimal and "fell 5%" for -5."""
    slack = 0.051 if abs(value) < 1000 else 0.51
    return any(abs(abs(n) - abs(value)) <= slack for n in numbers(text))


def grade(q: Q, text: str, tools: list[dict]) -> list[str]:
    used = {t["name"] for t in tools}
    problems = []
    if q.tools and not q.tools & used:
        problems.append(f"used {sorted(used) or 'no tools'}, expected one of {sorted(q.tools)}")
    if q.no_tools and used:
        problems.append(f"should not need tools, used {sorted(used)}")
    for sql in q.sql:
        value = float(next(iter(rows(sql)[0].values())))
        if not states(text, value):
            problems.append(f"missing figure {value:.2f}")
    problems += [f"should match {p}" for p in q.must if not re.search(p, text)]
    problems += [f"should not match {p}" for p in q.must_not if re.search(p, text)]
    real = {d["doc_id"] for t in tools if t["name"] == "search_documents" and t["ok"]
            for d in t["result"]["results"]}  # fmt: skip
    cited = {c.split("#")[0] for c in CITATION.findall(text)}
    if cited - real:
        problems.append(f"cited unknown sources {sorted(cited - real)}")
    if q.cites and not cited:
        problems.append("no citations")
    return problems


async def ask(q: Q, gate: asyncio.Semaphore) -> dict:
    async with gate:
        start, text, tools, usage, error = time.monotonic(), "", [], {}, None
        async for e in loop.answer(uuid.uuid4().hex, q.ask):
            if e["type"] == "text":
                text += e["text"]
            elif e["type"] == "tool_result":
                tools.append(e)
            elif e["type"] in ("error", "notice"):
                error = e["message"]
            elif e["type"] == "done":
                usage = e["usage"]
        problems = [error] if error else grade(q, text, tools)
        cost = sum(usage.get(k, 0) * p for k, p in PRICE.items()) / 1e6
        return {"question": q.ask, "passed": not problems, "problems": problems, "answer": text,
                "tools": [t["name"] for t in tools], "seconds": round(time.monotonic() - start, 1),
                "cost_usd": round(cost, 4)}  # fmt: skip


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--yes", action="store_true", help="confirm paid API calls")
    parser.add_argument("--limit", type=int, default=len(QUESTIONS))
    args = parser.parse_args()
    if not args.yes:
        raise SystemExit(f"This makes paid calls to {settings.llm_model}. Add --yes to run it.")
    if settings.live_feed != "replay":
        raise SystemExit("Run evals with LIVE_FEED=replay so answers are repeatable.")
    gate = asyncio.Semaphore(4)
    results = await asyncio.gather(*(ask(q, gate) for q in QUESTIONS[: args.limit]))
    for r in results:
        print(f"{'PASS' if r['passed'] else 'FAIL'}  {r['question']}")
        for p in r["problems"]:
            print(f"      {p}")
    passed = sum(r["passed"] for r in results)
    print(f"\n{passed}/{len(results)} passed · ${sum(r['cost_usd'] for r in results):.2f} · "
          f"slowest answer {max(r['seconds'] for r in results)}s")  # fmt: skip
    out = settings.data_dir / "eval_results.json"
    out.write_text(json.dumps(results, ensure_ascii=False, indent=1))
    print(f"Answers saved to {out}")


if __name__ == "__main__":
    asyncio.run(main())
