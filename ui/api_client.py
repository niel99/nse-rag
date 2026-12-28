"""Calls to the FastAPI backend. The UI holds no keys and touches no database."""

import json
import os
from collections.abc import Iterator

import httpx
import streamlit as st

API = os.environ.get("API_URL", "http://127.0.0.1:8000").rstrip("/") + "/api/v1"


class ApiError(Exception):
    pass


def get(path: str, **params):
    params = {k: v for k, v in params.items() if v is not None}
    try:
        response = httpx.get(f"{API}/{path}", params=params, timeout=60)
    except httpx.TransportError as exc:
        raise ApiError("The backend is not running. Start it with `uv run nse serve`.") from exc
    if response.status_code >= 400:
        try:
            detail = response.json()["detail"]
        except (ValueError, KeyError, TypeError):
            detail = f"error {response.status_code}"
        raise ApiError(str(detail))
    return response.json()


@st.cache_data(ttl=600, show_spinner=False)
def cached(path: str, **params):
    return get(path, **params)


def ask(session_id: str, question: str) -> Iterator[dict]:
    body = {"session_id": session_id, "question": question}
    try:
        with httpx.stream(
            "POST", f"{API}/chat", json=body, timeout=httpx.Timeout(10, read=300)
        ) as response:
            if response.status_code >= 400:
                yield {"type": "error", "message": f"The backend returned {response.status_code}."}
                return
            for line in response.iter_lines():
                if line.startswith("data: "):
                    yield json.loads(line[6:])
    except httpx.TransportError:
        yield {
            "type": "error",
            "message": "Lost contact with the backend. Is `uv run nse serve` still running?",
        }
