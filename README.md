# NSE Stock Assistant

Ask questions about Indian stocks in plain English. Answers are backed by exact NSE data, and
stock picks come from a rules-based ranking you can inspect and backtest.

- **Claude never supplies a number itself.** Prices, returns and rankings come from code. Claude
  chooses which tools to call and explains the results.
- **Documents answer "why".** Company filings and news are searched and cited, never used as a
  source of prices.
- **Weak results are shown too.** The backtest reports the period since 2025 separately.

Educational demo, not investment advice.

## How it works

```
Streamlit ──SSE──> FastAPI ──> Claude (claude-sonnet-5-6) ──MCP──> 10 read-only tools
                                                                    ├─ DuckDB: 5 years of prices
                                                                    ├─ Ranking and backtest
                                                                    ├─ Search: filings + news
                                                                    └─ Quotes: simulated or Kite
```

| Folder | Contents |
|---|---|
| `app/ingest` | Downloads from NSE and news feeds, builds the database |
| `app/market` | Split/bonus adjustment, indicators, queries, SQL guard |
| `app/algos` | Factor scores, picks, backtest |
| `app/rag` | Text chunks, local embeddings, keyword + vector search |
| `app/live` | Quote feeds: simulated, Zerodha Kite |
| `app/mcp_server.py`, `app/agent` | The tools, the prompt and the Claude loop |
| `ui` | Streamlit pages |

## Before you use or host this

- **NSE data:** `nse update` downloads from NSE's website automatically, and
  [NSE's terms of use](https://www.nseindia.com/nse-terms-of-use) restrict automated collection. Check
  that your use is allowed, and don't publish or share the downloaded data without permission.
- **Hosting:** the API has no login. Anyone who can reach it can ask questions billed to your Claude
  account, so keep it on your own machine or add a login and spending limits first.

## Setup

Needs [uv](https://docs.astral.sh/uv/); it installs Python 3.13 if you don't have it.

```sh
uv sync
cp .env.example .env
uv run nse update          # first run: well over an hour, then a few minutes a day
ant auth login             # or set ANTHROPIC_API_KEY in .env, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
uv run nse serve           # open http://127.0.0.1:8501
```

The first update downloads about 2,600 daily files at one request a second, a year of filings, and
a small embedding model. It can be interrupted and run again. Stop `nse serve` before updating,
because DuckDB allows one writer at a time.

The **Stock screen** page works without Claude access. Chat needs it, and each question is billed
to your Claude account.

## Questions to try

- How has TCS done against Nifty IT this year?
- Why did Reliance move last week?
- Suggest 5 low-risk stocks
- Which Nifty 500 stocks trade above their 200-day average but have an RSI under 35?
- Has your stock screen actually beaten the market?

## How picks are made

Each day the 500 most-traded stocks *as of that day* are scored from 0 to 100 on five factors.
Using today's index members for past dates would hide companies that later failed.

| Factor | Measures | Conservative | Balanced | Aggressive |
|---|---|---|---|---|
| Momentum | 6- and 12-month return, skipping the last month, divided by volatility | 15% | 35% | 50% |
| Trend | Price against its 50/200-day averages and 52-week high | 25% | 25% | 25% |
| Buying interest | Volume and delivery share against the stock's own history | 10% | 10% | 15% |
| Low risk | Volatility and largest fall | 45% | 20% | 0% |
| Pullback | RSI dip within an uptrend | 5% | 10% | 10% |

One sector can fill at most about 30% of a list. Weights were set from each profile's intent, not
tuned on past returns.

### Backtest

15 stocks, rebalanced monthly at the next day's open, 0.25% cost on each side, 2 January 2023 to
24 December 2026. Dividends are excluded on both sides.

| Annual return | Conservative | Balanced | Aggressive | Nifty 500 |
|---|---|---|---|---|
| Whole period | 17.4% | 18.2% | 28.6% | 11.2% |
| Before 2025 | 28.2% | 35.4% | 47.9% | 20.1% |
| **Since 2025** | 7.3% | 3.3% | 11.4% | 2.6% |
| Worst fall, whole period | -23.6% | -27.4% | -34.2% | -18.8% |

Most of the lead came before 2025. Since then Balanced has roughly matched the index (6.5% against
5.3% in total) with a deeper fall, and it beat the index in only 11 of 23 months. Four years is a
short test covering one broad market cycle, so treat these figures as a check on the method, not a
forecast.

## Live prices

By default quotes are **simulated** from the last close and labelled that way everywhere.

For real quotes you need a [Kite Connect](https://kite.trade) app (paid, ₹500 a month when checked in
December 2026):

1. Set its redirect URL to `http://127.0.0.1:8000/api/v1/kite/callback`.
2. In `.env`, set `LIVE_FEED=kite`, `KITE_API_KEY` and `KITE_API_SECRET`.
3. Restart, then use the login link in the app. Kite needs a new login each day.

Kite's terms do not allow showing its data to the public. In this mode the API refuses other
machines, and live prices are never saved. Host a public demo only with simulated quotes.

## Commands

| Command | Does |
|---|---|
| `nse update` | All four steps below, in order |
| `nse download` | Daily price and index files |
| `nse reference` | Symbol lists, splits, bonuses, dividends |
| `nse build` | Rebuilds the market tables and fills in special weekend sessions |
| `nse documents` | Filings, news and the search index (`--days`, `--no-pdf`) |
| `nse serve` | API and web app |

Run each with `uv run`. The tools are also served over MCP at `http://127.0.0.1:8000/mcp/` while the
app is running.

## Tests

```sh
uv run pytest
uv run python -m evals.run --yes --limit 5   # asks the real model; costs money
```

The evaluation has 30 questions on facts, comparisons, explanations, picks and things the app should
decline. Expected figures come from separate SQL, not from the app's own tools.

## Limitations

- No company fundamentals: no per-stock P/E, earnings or debt. The app says so when asked.
- Returns leave out dividends.
- Attachment text is indexed for Nifty 50 companies only; other filings have their NSE summary. News
  is the headline, summary and link, and builds up from the day you first run the app.
- NSE's download addresses are undocumented and may change.
- Overnight moves that no corporate action explains are listed in the `price_review` table, not
  corrected.
- Offering picks to other people in India generally requires SEBI Research Analyst registration. A
  disclaimer does not replace it.

## License

The code is under the [MIT License](LICENSE). It does not cover data, filings or news from NSE,
Zerodha or news publishers, which stay under their owners' terms.
