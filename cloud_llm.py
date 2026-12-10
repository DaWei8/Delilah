"""Optional free-tier Cloud Boost (Google Gemini Flash / Groq / OpenRouter) with seamless local fallback.

Simple commands always stay 100% local and instant. Only complex multi-step Agent reasoning,
page/note summarization, or screen-vision screenshots route to the cloud when an API key
is configured (via config.toml or environment variables), falling back locally if offline.
"""
from __future__ import annotations

import base64
import json
import os
import re
import urllib.request
from pathlib import Path

import config

_SENSITIVE_CLOUD_RE = re.compile(
    r"(?:"
    r"AIza[0-9A-Za-z_-]{30,}|gsk_[0-9A-Za-z]{20,}|sk-[0-9A-Za-z_-]{20,}|gh[pousr]_[0-9A-Za-z]{20,}|"
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|"
    r"(?:api[_-]?key|secret[_-]?key|access[_-]?token|password|passwd)\s*[:=]\s*\S+|"
    r"\b(?:acct|account\s*(?:no|number)|avail(?:able)?\s*bal(?:ance)?|ledger\s*bal(?:ance)?)\b|"
    r"/\.local/share/delilah|/\.config/delilah"
    r")",
    re.I,
)


def _blocked_for_privacy(*texts: str) -> bool:
    if not getattr(config, "PRIVATE_DATA_LOCAL_ONLY", True):
        return False
    for t in texts:
        if t and _SENSITIVE_CLOUD_RE.search(t):
            return True
    return False


def gemini_key() -> str:
    return (getattr(config, "GEMINI_API_KEY", "") or os.environ.get("GEMINI_API_KEY", "")).strip()


def groq_key() -> str:
    return (getattr(config, "GROQ_API_KEY", "") or os.environ.get("GROQ_API_KEY", "")).strip()


def openrouter_key() -> str:
    return (getattr(config, "OPENROUTER_API_KEY", "") or os.environ.get("OPENROUTER_API_KEY", "")).strip()


_KEYS = {"gemini": gemini_key, "groq": groq_key, "openrouter": openrouter_key}


def _pref() -> str:
    return (getattr(config, "AGENT_PROVIDER", "hybrid") or "hybrid").strip().lower()


def active_provider() -> str | None:
    pref = _pref()
    if pref == "local":
        return None
    if pref in _KEYS:
        return pref if _KEYS[pref]() else None
    return next((p for p in ("gemini", "groq", "openrouter") if _KEYS[p]()), None)


def vision_provider() -> str | None:
    """Who can look at a screenshot: Gemini or OpenRouter's Nemotron VL (Groq has no vision)."""
    pref = _pref()
    if pref == "local":
        return None
    if pref in ("gemini", "openrouter"):
        return pref if _KEYS[pref]() else None
    return next((p for p in ("gemini", "openrouter") if _KEYS[p]()), None)


def _gemini_chat(system: str, messages: list[dict], max_tokens: int = 240,
                 json_mode: bool = True, timeout: float = 8.0, temperature: float = 0.1) -> str | None:
    key = gemini_key()
    if not key:
        return None
    model = getattr(config, "GEMINI_MODEL", "gemini-2.5-flash")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
    contents = [
        {"role": "model" if m.get("role") == "assistant" else "user",
         "parts": [{"text": str(m.get("content", ""))}]}
        for m in messages
    ]
    gen_cfg: dict = {"temperature": temperature, "maxOutputTokens": max_tokens}
    if json_mode:
        gen_cfg["responseMimeType"] = "application/json"
    body = json.dumps({
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": contents,
        "generationConfig": gen_cfg,
    }).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
        parts = data["candidates"][0]["content"]["parts"]
        return "".join(p.get("text", "") for p in parts).strip() or None
    except Exception:
        return None


_COMPAT_URL = {
    "groq": "https://api.groq.com/openai/v1/chat/completions",
    "openrouter": "https://openrouter.ai/api/v1/chat/completions",
}


def _compat_model(prov: str, fast: bool) -> str:
    if prov == "groq":
        return getattr(config, "GROQ_MODEL", "llama-3.3-70b-versatile")
    if fast:
        return getattr(config, "OPENROUTER_FAST_MODEL", "nvidia/nemotron-3.5-lightning:free")
    return getattr(config, "OPENROUTER_MODEL", "nvidia/nemotron-3.5-super-vl:free")


def _compat_request(prov: str, payload: dict) -> urllib.request.Request:
    if prov == "openrouter":
        # Nemotron thinks before answering by default: far too slow for speech, and the thinking
        # counts against max_tokens (it could use the whole budget and leave no answer)
        payload["reasoning"] = {"enabled": False}
    return urllib.request.Request(
        _COMPAT_URL[prov],
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {_KEYS[prov]()}",
            "User-Agent": "Delilah/1.0",
        },
        method="POST",
    )


def _compat_chat(prov: str, system: str, messages: list[dict], max_tokens: int = 240, json_mode: bool = True,
                 timeout: float = 8.0, temperature: float = 0.1, fast: bool = False) -> str | None:
    """Chat with an OpenAI-compatible provider (Groq, OpenRouter). `fast` picks OpenRouter's quick model."""
    if not _KEYS[prov]():
        return None
    model = _compat_model(prov, fast)
    payload: dict = {
        "model": model,
        "messages": [{"role": "system", "content": system}] + [
            {"role": m.get("role", "user"), "content": str(m.get("content", ""))} for m in messages
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if json_mode and "lightning:free" not in model:     # the free Lightning has no JSON mode
        payload["response_format"] = {"type": "json_object"}
    try:
        with urllib.request.urlopen(_compat_request(prov, payload), timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
        return (data["choices"][0]["message"].get("content") or "").strip() or None
    except Exception:
        return None


def complete_json(system: str, messages: list[dict], max_tokens: int = 240, timeout: float = 8.0) -> str | None:
    if _blocked_for_privacy(system, *(str(m.get("content", "")) for m in messages)):
        return None
    prov = active_provider()
    if prov == "gemini":
        return _gemini_chat(system, messages, max_tokens=max_tokens, json_mode=True, timeout=timeout)
    if prov in _COMPAT_URL:
        return _compat_chat(prov, system, messages, max_tokens=max_tokens, json_mode=True, timeout=timeout)
    return None


def chat_text(system: str, messages: list[dict], max_tokens: int = 200,
              temperature: float = 0.7, timeout: float = 8.0) -> str | None:
    """Plain-text multi-turn reply from the configured cloud provider (None if none/offline)."""
    if _blocked_for_privacy(system, *(str(m.get("content", "")) for m in messages)):
        return None
    prov = active_provider()
    if prov == "gemini":
        return _gemini_chat(system, messages, max_tokens=max_tokens, json_mode=False,
                            timeout=timeout, temperature=temperature)
    if prov in _COMPAT_URL:
        return _compat_chat(prov, system, messages, max_tokens=max_tokens, json_mode=False,
                            timeout=timeout, temperature=temperature, fast=True)
    return None


def summarize(text: str, instr: str, max_tokens: int = 120) -> str | None:
    if _blocked_for_privacy(text, instr):
        return None
    prov = active_provider()
    if not prov:
        return None
    msgs = [{"role": "user", "content": text}]
    if prov == "gemini":
        return _gemini_chat(instr, msgs, max_tokens=max_tokens, json_mode=False)
    if prov in _COMPAT_URL:
        return _compat_chat(prov, instr, msgs, max_tokens=max_tokens, json_mode=False, fast=True)
    return None


def _iter_sse_json(resp):
    """Yield parsed JSON dicts from an HTTP text/event-stream response."""
    for raw in resp:
        line = raw.decode("utf-8", errors="ignore").strip()
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if not payload or payload == "[DONE]":
            break
        try:
            yield json.loads(payload)
        except Exception:
            continue


def summarize_stream(text: str, instr: str, max_tokens: int = 160, timeout: float = 8.0):
    """Yield text deltas via SSE from Gemini Flash, Groq or OpenRouter, or yield nothing on failure."""
    if _blocked_for_privacy(text, instr):
        return
    prov = active_provider()
    if not prov:
        return
    if prov == "gemini":
        key = gemini_key()
        if not key:
            return
        model = getattr(config, "GEMINI_MODEL", "gemini-2.5-flash")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:streamGenerateContent?alt=sse&key={key}"
        body = json.dumps({
            "systemInstruction": {"parts": [{"text": instr}]},
            "contents": [{"role": "user", "parts": [{"text": text}]}],
            "generationConfig": {"temperature": 0.15, "maxOutputTokens": max_tokens},
        }).encode("utf-8")
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                for data in _iter_sse_json(r):
                    parts = (((data.get("candidates") or [{}])[0].get("content") or {}).get("parts")) or []
                    for p in parts:
                        tok = p.get("text", "")
                        if tok:
                            yield tok
        except Exception:
            return
    elif prov in _COMPAT_URL:
        payload = {
            "model": _compat_model(prov, fast=True),
            "messages": [{"role": "system", "content": instr}, {"role": "user", "content": text}],
            "temperature": 0.15,
            "max_tokens": max_tokens,
            "stream": True,
        }
        try:
            with urllib.request.urlopen(_compat_request(prov, payload), timeout=timeout) as r:
                for data in _iter_sse_json(r):
                    delta = ((data.get("choices") or [{}])[0].get("delta") or {}).get("content", "")
                    if delta:
                        yield delta
        except Exception:
            return


def describe_image(
    img_path: str,
    prompt: str = "Describe what is visible on this screen concisely in 2 short spoken sentences.",
) -> str | None:
    prov = vision_provider()
    if not prov or not img_path or not Path(img_path).is_file():
        return None
    if prov == "openrouter":
        return _openrouter_image(img_path, prompt)
    key = gemini_key()
    model = getattr(config, "GEMINI_MODEL", "gemini-2.5-flash")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
    try:
        b64 = base64.b64encode(Path(img_path).read_bytes()).decode("ascii")
        body = json.dumps({
            "contents": [{"role": "user", "parts": [
                {"inlineData": {"mimeType": "image/png", "data": b64}},
                {"text": prompt},
            ]}],
            "generationConfig": {"temperature": 0.1, "maxOutputTokens": 160},
        }).encode("utf-8")
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=10.0) as r:
            data = json.loads(r.read().decode("utf-8"))
        parts = data["candidates"][0]["content"]["parts"]
        return "".join(p.get("text", "") for p in parts).strip() or None
    except Exception:
        return None


def _openrouter_image(img_path: str, prompt: str) -> str | None:
    """Screen vision through OpenRouter's Nemotron VL."""
    try:
        b64 = base64.b64encode(Path(img_path).read_bytes()).decode("ascii")
        mime = "image/jpeg" if img_path.lower().endswith((".jpg", ".jpeg")) else "image/png"
        payload = {
            "model": _compat_model("openrouter", fast=False),
            "messages": [{"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
                {"type": "text", "text": prompt},
            ]}],
            "temperature": 0.1,
            "max_tokens": 160,
        }
        with urllib.request.urlopen(_compat_request("openrouter", payload), timeout=15.0) as r:
            data = json.loads(r.read().decode("utf-8"))
        return (data["choices"][0]["message"].get("content") or "").strip() or None
    except Exception:
        return None
