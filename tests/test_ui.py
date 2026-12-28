"""Streamlit pages rendered headlessly from saved real tool results."""

import json
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from ui import api_client, cards

ROOT = Path(__file__).resolve().parents[1]
DATA = json.loads((ROOT / "tests/fixtures/ui.json").read_text())
SEARCH = next(t for t in DATA["tools"] if t["name"] == "search_documents")
DOC = SEARCH["result"]["results"][0]


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def fake_get(path, **params):
        api = DATA["api"]
        if path == "series":
            return {n: api["series"][n] for n in params["name"]}
        return api[path.split("/")[0]]

    for module in (api_client, cards):
        monkeypatch.setattr(module, "get", fake_get)
    api_client.cached.clear()


def page(name: str) -> AppTest:
    return AppTest.from_file(str(ROOT / "ui" / name), default_timeout=30)


def answer(monkeypatch, events: list[dict]) -> AppTest:
    monkeypatch.setattr(api_client, "ask", lambda *_: iter(events))
    app = page("chat.py").run()
    assert not app.exception
    app.chat_input[0].set_value("Tell me").run()
    assert not app.exception, app.exception
    return app


@pytest.mark.parametrize(
    "tool", DATA["tools"], ids=lambda t: f"{t['name']}-{t['input'].get('symbol', '')}"
)
def test_every_card_renders(monkeypatch, tool):
    app = answer(monkeypatch, [tool, {"type": "text", "text": "Here you go."}])
    assert not app.error
    assert any("Here you go." in m.value for m in app.markdown)
    app.run()  # redraw from history
    assert not app.exception


def test_simulated_quote_is_labelled(monkeypatch):
    tool = DATA["tools"][0]
    assert tool["result"]["status"] == "simulated"
    app = answer(monkeypatch, [tool])
    shown = " ".join(m.value for m in app.markdown) + " ".join(c.value for c in app.caption)
    assert "Simulated, not a real price" in shown and "Last real close" in shown


def test_citations_link_only_to_real_sources(monkeypatch):
    text = (
        f"It grew [[{DOC['doc_id']}]] and again [[{DOC['doc_id']}]], but [[filing-999]] is made up."
    )
    app = answer(monkeypatch, [SEARCH, {"type": "text", "text": text}])
    body = next(m.value for m in app.markdown if "It grew" in m.value)
    assert body.count(DOC["url"]) == 2 and "999" not in body and "[[" not in body


def test_untrusted_titles_are_escaped():
    title = cards.plain("[click](javascript:alert(1)) :red[x] <b>")
    assert "\\[click\\]" in title and "\\<b" in title
    body, cited = cards.cited_text("x [[d1]]", {"d1": {"url": "javascript:alert(1)"}})
    assert "javascript" not in body and len(cited) == 1


def test_errors_are_shown(monkeypatch):
    app = answer(monkeypatch, [{"type": "error", "message": "The backend is down"}])
    assert app.error[0].value == "The backend is down"


def test_picks_page():
    app = page("picks.py").run()
    assert not app.exception and len(app.dataframe) == 2
