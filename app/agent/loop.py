"""The question-answering loop: Claude calling our MCP tools, streamed as simple events."""

import asyncio
import json
import logging
from collections import OrderedDict
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

import anthropic
from anthropic.lib.tools.mcp import async_mcp_tool
from mcp import Client

from app.agent.prompt import SYSTEM, with_context
from app.core.config import settings
from app.market.queries import latest_day
from app.mcp_server import mcp

log = logging.getLogger(__name__)

MAX_TURNS = 12
MAX_TOKENS = 16_000
MAX_CONVERSATIONS = 200
FALLBACK_BETA = "server-side-fallback-2026-07-01"


@dataclass
class Conversation:
    messages: list = field(default_factory=list)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


_conversations: OrderedDict[str, Conversation] = OrderedDict()


def conversation(session_id: str) -> Conversation:
    c = _conversations.setdefault(session_id, Conversation())
    _conversations.move_to_end(session_id)
    while len(_conversations) > MAX_CONVERSATIONS:
        _conversations.popitem(last=False)
    return c


def forget(session_id: str) -> None:
    _conversations.pop(session_id, None)


def _tool_text(content) -> str:
    if isinstance(content, str):
        return content
    return "".join(b["text"] for b in content or [] if b.get("type") == "text")


def tool_events(response: dict, calls: dict) -> list[dict]:
    """One event per tool result, carrying the exact JSON the UI draws its cards from."""
    events = []
    for block in response["content"]:
        if block.get("type") != "tool_result":
            continue
        call = calls.get(block["tool_use_id"])
        text = _tool_text(block.get("content"))
        failed = bool(block.get("is_error"))
        try:
            result = None if failed else json.loads(text)
        except ValueError:
            failed, result = True, None
        events.append(
            {
                "type": "tool_result",
                "id": block["tool_use_id"],
                "name": call.name if call else "unknown",
                "input": call.input if call else {},
                "ok": not failed,
                "result": result,
                "error": text[:500] if failed else None,
            }
        )
    return events


def explain(exc: BaseException) -> str:
    while isinstance(exc, BaseExceptionGroup):  # the MCP client's task group wraps errors
        exc = exc.exceptions[0]
    if isinstance(exc, (anthropic.AuthenticationError, anthropic.PermissionDeniedError)):
        return "Claude API sign-in failed. Check ANTHROPIC_API_KEY, or run `ant auth login`."
    if isinstance(exc, anthropic.RateLimitError):
        return "The Claude API rate limit was reached. Wait a moment and try again."
    if isinstance(exc, anthropic.APITimeoutError):
        return "The Claude API took too long to respond. Please try again."
    if isinstance(exc, anthropic.APIConnectionError):
        return "Could not reach the Claude API. Check the internet connection."
    if isinstance(exc, anthropic.APIStatusError):
        return f"The Claude API returned an error ({exc.status_code}): {exc.message[:300]}"
    if "authentication" in str(exc).lower() or "api_key" in str(exc).lower():
        return "No Claude API credentials found. Set ANTHROPIC_API_KEY in .env, or run `ant auth login`. Then restart the app."
    return "Something went wrong while answering. The server log has the details."


async def answer(
    session_id: str, question: str, client: anthropic.AsyncAnthropic | None = None
) -> AsyncIterator[dict]:
    """Yield text, tool_start, tool_result, notice, error and done events.

    History is only extended after a complete answer, so a failed or refused question leaves the
    conversation as it was. Earlier messages are never edited.
    """
    convo = conversation(session_id)
    async with convo.lock:
        try:
            async for event in _run(convo, question, client):
                yield event
        except Exception as exc:
            log.exception("answer failed")
            yield {"type": "error", "message": explain(exc)}


async def _run(convo: Conversation, question: str, client) -> AsyncIterator[dict]:
    client = client or anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key or None)
    user = {"role": "user", "content": with_context(question, str(latest_day()))}
    added: list = [user]
    usage = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0}
    stop_reason = None

    async with Client(mcp) as tools_client:
        listed = (await tools_client.list_tools()).tools
        runner = client.beta.messages.tool_runner(
            model=settings.llm_model,
            max_tokens=MAX_TOKENS,
            system=SYSTEM,
            tools=[async_mcp_tool(t, tools_client) for t in listed],
            messages=[*convo.messages, user],
            thinking={"type": "adaptive"},
            output_config={"effort": settings.llm_effort},
            cache_control={"type": "ephemeral"},
            max_iterations=MAX_TURNS,
            betas=[FALLBACK_BETA],
            fallbacks="default",
            # Fallback models are only tried reliably when the full conversation is sent.
            thread=False,
            stream=True,
        )
        async for stream in runner:
            async for event in stream:
                if event.type == "text":
                    yield {"type": "text", "text": event.text}
                elif event.type == "content_block_stop":
                    block = event.content_block
                    if block.type == "tool_use":
                        yield {"type": "tool_start", "id": block.id, "name": block.name,
                               "input": block.input}  # fmt: skip
            message = await stream.get_final_message()
            stop_reason = message.stop_reason
            usage["input"] += message.usage.input_tokens
            usage["output"] += message.usage.output_tokens
            usage["cache_read"] += message.usage.cache_read_input_tokens or 0
            usage["cache_write"] += message.usage.cache_creation_input_tokens or 0
            added.append({"role": "assistant", "content": message.content})
            if stop_reason != "tool_use":
                if stop_reason == "pause_turn":
                    continue
                break
            calls = {b.id: b for b in message.content if b.type == "tool_use"}
            response = await runner.generate_tool_call_response()
            if response is None:
                break
            added.append(response)
            for event in tool_events(response, calls):
                yield event
            yield {"type": "text_break"}

    if stop_reason == "end_turn":
        convo.messages.extend(added)
    elif stop_reason == "refusal":
        yield {
            "type": "error",
            "message": "Claude declined to answer this question. Try rephrasing it.",
        }
    elif stop_reason == "max_tokens":
        yield {"type": "notice", "message": "The answer was cut off because it became too long."}
    elif stop_reason == "tool_use":
        yield {
            "type": "notice",
            "message": "Stopped after too many lookups. Try a narrower question.",
        }
    else:
        yield {"type": "error", "message": f"The answer ended unexpectedly ({stop_reason})."}
    yield {"type": "done", "stop_reason": stop_reason, "usage": usage}
