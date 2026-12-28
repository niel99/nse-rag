import uuid

import streamlit as st

from ui import cards
from ui.api_client import ask

EXAMPLES = [
    "How has TCS done against Nifty IT this year?",
    "Why did Reliance move last week?",
    "Suggest 5 low-risk stocks",
    "What happened in the market in the last session?",
]
state = st.session_state
state.setdefault("session_id", uuid.uuid4().hex)
state.setdefault("chat", [])


def show_answer(message: dict, index: int) -> None:
    text, cited = cards.cited_text(message["text"], cards.sources_in(message["tools"]))
    st.markdown(text)
    cards.sources(cited)
    for i, tool in enumerate(message["tools"]):
        cards.render(tool, f"m{index}-t{i}")
    for level, note in message["notes"]:
        (st.error if level == "error" else st.warning)(note)


def stream_answer(question: str) -> dict:
    message = {"role": "assistant", "text": "", "tools": [], "notes": []}
    status = st.status("Thinking…")
    body = st.empty()
    for event in ask(state.session_id, question):
        kind = event["type"]
        if kind == "text":
            message["text"] += event["text"]
            text, _ = cards.cited_text(message["text"], cards.sources_in(message["tools"]))
            body.markdown(text + " ▌")
        elif kind == "tool_start":
            label = cards.TOOL_LABELS.get(event["name"], event["name"])
            status.update(label=f"{label}…")
            detail = ", ".join(f"{k}: {v}" for k, v in event["input"].items() if k != "sql")
            status.markdown(f"{label} · {cards.plain(detail)}" if detail else label)
        elif kind == "tool_result":
            message["tools"].append(event)
            if not event["ok"]:
                status.caption(cards.plain(event["error"] or "No result"))
        elif kind == "text_break" and message["text"]:
            message["text"] += "\n\n"
        elif kind in ("error", "notice"):
            message["notes"].append((kind, event["message"]))
    failed = any(level == "error" for level, _ in message["notes"])
    n = len(message["tools"])
    status.update(
        label="Could not finish" if failed else f"Used {n} lookup{'s' * (n != 1)}" if n else "Done",
        state="error" if failed else "complete",
    )
    body.empty()
    return message


st.title("Ask about NSE stocks")
st.caption(
    "Prices and rankings come from NSE data, not the AI's memory. Educational use only, not "
    "investment advice."
)

for i, message in enumerate(state.chat):
    with st.chat_message(message["role"]):
        if message["role"] == "user":
            st.markdown(cards.plain(message["text"]))
        else:
            show_answer(message, i)

question = st.chat_input("Ask about a stock, an index or the market") or state.pop("example", None)
if not state.chat and not question:
    for column, example in zip(st.columns(2) * 2, EXAMPLES, strict=True):
        if column.button(example, width="stretch"):
            state.example = example
            st.rerun()

if question:
    state.chat.append({"role": "user", "text": question})
    with st.chat_message("user"):
        st.markdown(cards.plain(question))
    with st.chat_message("assistant"):
        answer = stream_answer(question)
        state.chat.append(answer)
        show_answer(answer, len(state.chat) - 1)

if state.chat and st.sidebar.button("New chat", icon=":material/add:", width="stretch"):
    state.chat, state.session_id = [], uuid.uuid4().hex
    st.rerun()
