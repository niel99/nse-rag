"""`nse` command line."""

import argparse
from datetime import date, timedelta


def _day(value: str) -> date:
    return date.fromisoformat(value)


def fill_gaps(gaps: list[tuple[str, str]]) -> int:
    """Fetch special weekend sessions that the previous-close check says are missing."""
    from app.ingest.daily_files import download
    from app.ingest.http import NseClient

    days = []
    for before, after in gaps:
        day = _day(before) + timedelta(days=1)
        # Longer gaps are an unfinished backfill, not a special session.
        while day < _day(after) and (_day(after) - _day(before)).days <= 7:
            days.append(day)
            day += timedelta(days=1)
    return download(NseClient(), days)["saved"] if days else 0


def serve() -> int:
    """Run the API and Streamlit together; stopping one stops the other."""
    import subprocess
    import sys
    import time

    from app.core.config import ROOT

    commands = [
        ["uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000"],
        ["streamlit", "run", "ui/streamlit_app.py", "--server.address", "127.0.0.1",
         "--server.port", "8501", "--server.headless", "true",  # headless skips the email prompt
         "--browser.gatherUsageStats", "false"],
    ]  # fmt: skip
    processes = [subprocess.Popen([sys.executable, "-m", *c], cwd=ROOT) for c in commands]
    print("Open http://127.0.0.1:8501 (the first page takes about 10 seconds)", flush=True)
    try:
        while all(p.poll() is None for p in processes):
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        for p in processes:
            p.terminate()
        for p in processes:
            p.wait(timeout=15)
    crashed = [p for p in processes if p.returncode not in (0, -15)]  # -15: stopped by us
    return 1 if crashed else 0


def main() -> None:
    parser = argparse.ArgumentParser(prog="nse")
    commands = parser.add_subparsers(dest="command", required=True)
    window = argparse.ArgumentParser(add_help=False)
    window.add_argument("--start", type=_day, default=date.today() - timedelta(days=5 * 365 + 30))
    window.add_argument("--end", type=_day, default=date.today())
    docs = argparse.ArgumentParser(add_help=False)
    docs.add_argument("--days", type=int, default=365, help="how far back to fetch filings")
    docs.add_argument("--no-pdf", action="store_true", help="skip Nifty 50 attachment text")
    commands.add_parser(
        "update", parents=[window, docs], help="do everything below in order; safe to repeat daily"
    )
    commands.add_parser("download", parents=[window], help="download daily price and index files")
    commands.add_parser("reference", help="refresh symbol lists and corporate actions")
    commands.add_parser("build", help="rebuild market tables from downloaded files")
    commands.add_parser("documents", parents=[docs], help="fetch filings and news, then index them")
    commands.add_parser("serve", help="start the API and the web app")
    args = parser.parse_args()
    if args.command == "serve":
        raise SystemExit(serve())

    from app.db.db import connect
    from app.ingest.build import build
    from app.ingest.daily_files import download, weekdays
    from app.ingest.http import NseClient
    from app.ingest.reference import fetch_corporate_actions, fetch_lists

    everything = args.command == "update"
    failed = 0
    con = None
    if everything or args.command in ("build", "documents"):
        try:
            con = connect()  # first, so a running app is reported before a long download
        except RuntimeError as error:
            raise SystemExit(str(error)) from None
    if everything or args.command == "download":
        failed = download(NseClient(), weekdays(args.start, args.end))["failed"]
    if everything or args.command == "reference":
        client = NseClient()
        fetch_lists(client)
        fetch_corporate_actions(client, date.today() - timedelta(days=5 * 365 + 30), date.today())
    if everything or args.command == "build":
        report = build(con)
        if fill_gaps(report["missing_sessions"]):
            report = build(con)
        for key, value in report.items():
            print(f"{key}: {value}")
    if everything or args.command == "documents":
        from app.ingest import filings, news
        from app.rag.index import index_new

        client = NseClient()
        filings.fetch(client, date.today() - timedelta(days=args.days), date.today())
        print(f"new filings: {filings.load(con)}")
        print(f"news: {news.load(con)}")
        if not args.no_pdf:
            print(f"attachments: {filings.fetch_pdfs(client, con)}")
        print(f"chunks added: {index_new(con)}")
    raise SystemExit(1 if failed else 0)


if __name__ == "__main__":
    main()
