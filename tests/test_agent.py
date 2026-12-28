"""The agent loop against a scripted Claude API: real SDK, real MCP tools, tiny database."""

import asyncio
import json
from datetime import datetime

import anthropic
import duckdb
import httpx2
import pytest

from app.agent import loop
from app.db import db


@pytest.fixture(autouse=True)
def tiny_db():
    con = duckdb.connect()
    con.execute("CREATE TABLE daily AS SELECT 'TCS' AS symbol, DATE '2026-12-24' AS date")
    con.execute("CREATE TABLE stocks AS SELECT 'TCS' AS symbol")
    con.execute("CREATE TABLE index_prices AS SELECT 'Nifty 50' AS name, 25280.4 AS close")
    con.execute("CREATE TABLE corporate_actions AS SELECT 'TCS' AS symbol")
    db.use_connection(con)
    loop._conversations.clear()
    yield
    db.use_connection(None)


def sse(blocks: list[dict], stop: str) -> str:
    start = {"id": "msg_1", "type": "message", "role": "assistant", "model": "claude-sonnet-5-6",
             "content": [], "stop_reason": None, "stop_sequence": None,
             "usage": {"input_tokens": 10, "output_tokens": 1}}  # fmt: skip
    events = [{"type": "message_start", "message": start}]
    for i, b in enumerate(blocks):
        if b["type"] == "text":
            events.append({"type": "content_block_start", "index": i,
                           "content_block": {"type": "text", "text": ""}})  # fmt: skip
            delta = {"type": "text_delta", "text": b["text"]}
        else:
            events.append({"type": "content_block_start", "index": i,
                           "content_block": {**b, "input": {}}})  # fmt: skip
            delta = {"type": "input_json_delta", "partial_json": json.dumps(b["input"])}
        events.append({"type": "content_block_delta", "index": i, "delta": delta})
        events.append({"type": "content_block_stop", "index": i})
    events.append({"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None},
                   "usage": {"output_tokens": 5}})  # fmt: skip
    events.append({"type": "message_stop"})
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)


def fake_client(replies: list, seen: list) -> anthropic.AsyncAnthropic:
    queue = list(replies)

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(json.loads(request.content))
        reply = queue.pop(0)
        if isinstance(reply, int):
            body = {
                "type": "error",
                "error": {"type": "authentication_error", "message": "bad key"},
            }
            return httpx2.Response(reply, json=body)
        return httpx2.Response(200, text=reply, headers={"content-type": "text/event-stream"})

    return anthropic.AsyncAnthropic(
        api_key="test", max_retries=0,
        http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)),
    )  # fmt: skip


def ask(client, question="How is Nifty?") -> list[dict]:
    async def collect():
        return [e async for e in loop.answer("session-1", question, client)]

    return asyncio.run(collect())


def call(sql: str) -> dict:
    return {"type": "tool_use", "id": "toolu_1", "name": "run_sql", "input": {"sql": sql}}


def test_tool_round_trip_and_follow_up():
    seen = []
    client = fake_client([
        sse([call("SELECT close FROM index_prices")], "tool_use"),
        sse([{"type": "text", "text": "Nifty closed at 25,280.40."}], "end_turn"),
        sse([{"type": "text", "text": "You're welcome."}], "end_turn"),
    ], seen)  # fmt: skip
    events = ask(client)
    assert [e["type"] for e in events] == [
        "tool_start",
        "tool_result",
        "text_break",
        "text",
        "done",
    ]
    assert events[1]["ok"] and events[1]["result"]["rows"] == [[25280.4]]

    first = seen[0]
    assert first["model"] == "claude-sonnet-5-6" and first["output_config"] == {"effort": "medium"}
    assert first["fallbacks"] == "default" and "thread" not in first
    assert len(first["tools"]) == 10
    assert str(datetime.now().year) not in first["system"]  # nothing volatile in the cached prefix

    ask(client, "Thanks")
    # Follow-ups extend the earlier conversation without changing it.
    assert seen[2]["messages"][: len(seen[1]["messages"])] == seen[1]["messages"]
    assert [m["role"] for m in seen[2]["messages"]] == [
        "user",
        "assistant",
        "user",
        "assistant",
        "user",
    ]


def test_rejected_sql_is_reported_to_the_model_and_ui():
    seen = []
    client = fake_client([
        sse([call("DROP TABLE daily")], "tool_use"),
        sse([{"type": "text", "text": "I can't do that."}], "end_turn"),
    ], seen)  # fmt: skip
    result = ask(client)[1]
    assert not result["ok"] and "Only SELECT" in result["error"]
    assert seen[1]["messages"][-1]["content"][0]["is_error"] is True


def test_refusal_and_auth_failure_leave_history_untouched():
    events = ask(fake_client([sse([], "refusal")], []))
    assert events[0]["type"] == "error" and "declined" in events[0]["message"]
    events = ask(fake_client([401], []))
    assert events[-1]["type"] == "error" and "sign-in failed" in events[-1]["message"]
    assert loop.conversation("session-1").messages == []
