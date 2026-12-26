"""
llm_http.py — one chat completion over plain HTTP (stdlib only).

GitHub Models answered 200 OK but the OpenAI SDK handed back a bare string
("'str' object has no attribute 'choices'"), which means the reply did not
arrive as plain JSON. This parses the reply ourselves: JSON first, then
server-sent-event lines, and otherwise raises with the first part of the body
so the run log shows exactly what came back.
"""

import json
import logging
import os
import time
import urllib.error
import urllib.request
from types import SimpleNamespace

log = logging.getLogger(__name__)
DEFAULT_BASE = "https://openrouter.ai/api/v1"


def _wrap(text: str):
    """Shape the text like an OpenAI SDK response so callers stay unchanged."""
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text))])


def _content(raw: str, ctype: str) -> str:
    text = raw.strip()
    try:
        data = json.loads(text)
    except ValueError:
        parts = []
        for line in text.splitlines():
            line = line.strip()
            if not line.startswith("data:"):
                continue
            chunk = line[5:].strip()
            if chunk == "[DONE]":
                continue
            try:
                d = json.loads(chunk)
            except ValueError:
                continue
            for ch in d.get("choices", []):
                parts.append((ch.get("delta") or {}).get("content")
                             or (ch.get("message") or {}).get("content") or "")
        if parts:
            return "".join(parts)
        raise RuntimeError(f"LLM reply was not JSON (content-type {ctype!r}): {text[:300]!r}")
    if isinstance(data, dict) and data.get("error"):
        raise RuntimeError(f"LLM error: {str(data['error'])[:300]}")
    try:
        return data["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError):
        raise RuntimeError(f"LLM reply had no choices (content-type {ctype!r}): {text[:300]!r}")


def completion(model: str, messages: list, max_tokens: int = 500, title: str = "bot", **_ignored):
    base = (os.getenv("LLM_BASE_URL") or DEFAULT_BASE).rstrip("/")
    key = os.getenv("LLM_API_KEY") or os.getenv("OPENROUTER_API_KEY", "")
    body = json.dumps({"model": model, "messages": messages,
                       "max_tokens": max_tokens, "stream": False}).encode()
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
        "X-Title": title,
    }
    if "github" in base:
        headers["X-GitHub-Api-Version"] = "2022-11-28"
    for attempt in range(2):
        req = urllib.request.Request(base + "/chat/completions", data=body, method="POST", headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                ctype = r.headers.get("content-type", "")
                raw = r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            msg = e.read().decode("utf-8", "replace")[:300]
            if e.code == 429 and attempt == 0:
                time.sleep(25)
                continue
            raise RuntimeError(f"LLM HTTP {e.code}: {msg}")
        return _wrap(_content(raw, ctype))
    raise RuntimeError("LLM rate limited twice")
