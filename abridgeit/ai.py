"""Bring your own key: the AI through an OpenAI-compatible API (OpenRouter, or any endpoint that speaks
OpenAI's chat completions: OpenAI, Groq, DeepSeek, Mistral, Gemini's compatible endpoint…),
as well as Claude Code with the user's Claude subscription (planner.ask_claude).

Plain HTTPS with the standard library, no SDK. The key is kept in Windows Credential Manager (or comes
from an environment variable such as OPENROUTER_API_KEY), never in settings.json.
"""
from __future__ import annotations

import ctypes
import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

# provider -> (label, base URL ("" = the user's), environment variable with the key)
PROVIDERS = {
    "claude": ("Claude Code (claude -p, your Claude subscription)", "", ""),
    "openrouter": ("OpenRouter (your API key)", "https://openrouter.ai/api/v1", "OPENROUTER_API_KEY"),
    "openai": ("OpenAI-compatible endpoint (your API key)", "", "OPENAI_API_KEY"),
}
RETRIES = 3                  # rate limits and server errors are tried again, after 5, 15 s


def is_api(settings) -> bool:
    return settings.ai_provider in PROVIDERS and settings.ai_provider != "claude"


@dataclass
class Endpoint:
    provider: str
    base: str
    key: str

    @property
    def openrouter(self) -> bool:
        return self.provider == "openrouter" or "openrouter.ai" in self.base


def endpoint(settings) -> Endpoint:
    p = settings.ai_provider
    base = PROVIDERS[p][1] or settings.api_base
    return Endpoint(p, base.rstrip("/"), get_key(p))


# ---------------------------------------------------------------- the key

def get_key(provider: str) -> str:
    """The saved key, else the provider's environment variable, else ""."""
    return _cred_read(_target(provider)) or os.environ.get(PROVIDERS.get(provider, ("", "", ""))[2] or "-", "")


def saved_key(provider: str) -> bool:
    return bool(_cred_read(_target(provider)))


def set_key(provider: str, key: str) -> None:
    """Save the key ("" removes it)."""
    if key:
        _cred_write(_target(provider), key)
    else:
        _cred_delete(_target(provider))


def _target(provider: str) -> str:
    return f"AbridgeIt/{provider}"


class _CREDENTIAL(ctypes.Structure):
    _fields_ = [("Flags", ctypes.c_uint32), ("Type", ctypes.c_uint32), ("TargetName", ctypes.c_wchar_p),
                ("Comment", ctypes.c_wchar_p), ("LastWritten", ctypes.c_uint64),
                ("CredentialBlobSize", ctypes.c_uint32), ("CredentialBlob", ctypes.POINTER(ctypes.c_char)),
                ("Persist", ctypes.c_uint32), ("AttributeCount", ctypes.c_uint32), ("Attributes", ctypes.c_void_p),
                ("TargetAlias", ctypes.c_wchar_p), ("UserName", ctypes.c_wchar_p)]


_GENERIC, _LOCAL_MACHINE = 1, 2           # CRED_TYPE_GENERIC, CRED_PERSIST_LOCAL_MACHINE


def _advapi():
    return ctypes.WinDLL("advapi32", use_last_error=True) if os.name == "nt" else None


def _cred_read(target: str) -> str:
    api = _advapi()
    if not api:
        return ""
    p = ctypes.POINTER(_CREDENTIAL)()
    if not api.CredReadW(target, _GENERIC, 0, ctypes.byref(p)):
        return ""
    try:
        c = p.contents
        return ctypes.string_at(c.CredentialBlob, c.CredentialBlobSize).decode("utf-8")
    finally:
        api.CredFree(p)


def _cred_write(target: str, secret: str) -> None:
    api = _advapi()
    if not api:
        raise RuntimeError("Saving the key needs Windows; set the provider's environment variable instead.")
    blob = secret.encode("utf-8")
    c = _CREDENTIAL(Type=_GENERIC, TargetName=target, CredentialBlobSize=len(blob),
                    CredentialBlob=ctypes.cast(ctypes.create_string_buffer(blob, len(blob)),
                                               ctypes.POINTER(ctypes.c_char)),
                    Persist=_LOCAL_MACHINE, UserName="AbridgeIt")
    if not api.CredWriteW(ctypes.byref(c), 0):
        raise OSError(ctypes.get_last_error(), "Couldn't save the key in Windows Credential Manager")


def _cred_delete(target: str) -> None:
    api = _advapi()
    if api:
        api.CredDeleteW(target, _GENERIC, 0)


# ---------------------------------------------------------------- requests

def _ssl():
    from .dictionary import _ssl_context
    return _ssl_context()


class ApiError(RuntimeError):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


def _request(ep: Endpoint, path: str, body: dict | None = None, timeout: float = 60) -> dict:
    if not ep.base:
        raise RuntimeError("No endpoint URL: set it in Settings → AI.")
    headers = {"Content-Type": "application/json"}
    if ep.key:
        headers["Authorization"] = f"Bearer {ep.key}"
    data = json.dumps(body).encode("utf-8") if body is not None else None
    for attempt in range(RETRIES):
        req = urllib.request.Request(ep.base + path, data=data, headers=headers,
                                     method="POST" if data is not None else "GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=_ssl()) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = _error_text(exc)
            if exc.code in (429, 500, 502, 503, 504) and attempt < RETRIES - 1:
                time.sleep(5 + 10 * attempt)
                continue
            hint = {401: " (check the API key)", 402: " (out of credits)", 404: " (check the URL and model name)",
                    429: " (rate limited)"}.get(exc.code, "")
            raise ApiError(exc.code, f"{ep.base}: HTTP {exc.code}{hint}: {detail}") from None
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Couldn't reach {ep.base}: {exc.reason}") from None
    raise RuntimeError("unreachable")


def _error_text(exc: urllib.error.HTTPError) -> str:
    try:
        body = exc.read().decode("utf-8", "replace")
    except OSError:
        return exc.reason or ""
    try:
        err = json.loads(body).get("error")
        msg = err.get("message") if isinstance(err, dict) else err
        return str(msg or body)[:500]
    except (ValueError, AttributeError):
        return body[:500]


# Per run: what an endpoint's model turned out not to accept, so it isn't sent to it again.
_NO_JSON: set[tuple[str, str]] = set()               # (base, model) that refused JSON mode
_COMPLETION_TOKENS: set[tuple[str, str]] = set()     # (base, model) wanting max_completion_tokens
_PARAMS: dict[str, dict[str, set[str]]] = {}         # base -> model -> supported parameters (OpenRouter)


def _supported(ep: Endpoint, model: str) -> set[str] | None:
    """The parameters OpenRouter says the model takes; None if not known."""
    if not ep.openrouter:
        return None
    if ep.base not in _PARAMS:
        try:
            _PARAMS[ep.base] = {m.id: m.params for m in models(ep)}
        except RuntimeError:
            _PARAMS[ep.base] = {}
    return _PARAMS[ep.base].get(model)


def chat(ep: Endpoint, system: str, prompt: str, model: str, timeout: float = 1200, *, json_mode: bool = False,
         max_tokens: int = 0, temperature: float | None = None) -> tuple[str, dict]:
    """One reply, and its usage record (tokens, cost if the endpoint says). json_mode: ask for a JSON object
    where the model can do that (the prompt asks for JSON anyway). max_tokens 0 and temperature None:
    not sent, so the endpoint's defaults apply."""
    if not model:
        raise RuntimeError("No model chosen: set one in Settings → AI.")
    body = {"model": model, "messages": [{"role": "system", "content": system},
                                         {"role": "user", "content": prompt}]}
    if ep.openrouter:
        body["usage"] = {"include": True}            # the call's cost in the reply
    params = _supported(ep, model)
    here = (ep.base, model)
    if json_mode and here not in _NO_JSON and (params is None or "response_format" in params):
        body["response_format"] = {"type": "json_object"}
    if max_tokens:
        body["max_completion_tokens" if here in _COMPLETION_TOKENS else "max_tokens"] = max_tokens
    if temperature is not None:
        body["temperature"] = temperature
    while True:
        try:
            data = _request(ep, "/chat/completions", body, timeout)
            break
        except ApiError as exc:
            text = str(exc).lower()
            if exc.code not in (400, 422):
                raise
            if "response_format" in body and ("response_format" in text or "json" in text):
                _NO_JSON.add(here)                   # this model can't: the prompt's own request will do
                del body["response_format"]
            elif "max_tokens" in body and "max_completion_tokens" in text:
                _COMPLETION_TOKENS.add(here)         # OpenAI's reasoning models name it differently
                body["max_completion_tokens"] = body.pop("max_tokens")
            elif "temperature" in body and "temperature" in text:
                raise RuntimeError(f"{exc}\n{model} doesn't take a temperature: clear it in Settings → AI "
                                   "(Reset to defaults).") from None
            else:
                raise
    if data.get("error"):
        err = data["error"]
        raise RuntimeError(f"{model}: {err.get('message') if isinstance(err, dict) else err}")
    choices = data.get("choices") or []
    if not choices:
        raise RuntimeError(f"{model}: no reply")
    msg = choices[0].get("message") or {}
    text = msg.get("content") or ""
    if isinstance(text, list):                       # content parts
        text = "".join(p.get("text", "") for p in text if isinstance(p, dict))
    reason = choices[0].get("finish_reason") or ""
    if reason == "length":
        raise RuntimeError(f"{model}: the reply was cut off at its length limit"
                           + (f" ({max_tokens:,} max output tokens in Settings → AI)." if max_tokens else "."))
    if not text.strip():
        raise RuntimeError(f"{model}: no text in the reply ({reason or 'empty reply'})")
    u = data.get("usage") or {}
    usage = {"model": data.get("model") or model, "input_tokens": u.get("prompt_tokens", 0),
             "output_tokens": u.get("completion_tokens", 0), "cost_usd": u.get("cost")}
    return text, usage


@dataclass
class Model:
    id: str
    name: str = ""
    context: int = 0              # tokens; 0 = not said
    prompt_price: float = 0.0     # dollars per million tokens
    completion_price: float = 0.0
    params: set[str] = field(default_factory=set)    # parameters it takes, when the endpoint says (OpenRouter)

    def label(self) -> str:
        parts = []
        if self.context:
            parts.append(f"{self.context // 1000}k context")
        if self.prompt_price or self.completion_price:
            parts.append(f"${self.prompt_price:g} / ${self.completion_price:g} per M tokens")
        return self.id + (f"  ({', '.join(parts)})" if parts else "")


def models(ep: Endpoint) -> list[Model]:
    """The endpoint's models, as its /models lists them (OpenRouter also gives context and prices)."""
    data = _request(ep, "/models")
    out = []
    for m in data.get("data") or data.get("models") or []:
        if not isinstance(m, dict) or not m.get("id"):
            continue
        price = m.get("pricing") or {}

        def per_m(v):
            try:
                return round(float(v) * 1e6, 3)
            except (TypeError, ValueError):
                return 0.0
        out.append(Model(m["id"], m.get("name", ""), int(m.get("context_length") or 0),
                         per_m(price.get("prompt")), per_m(price.get("completion")),
                         set(m.get("supported_parameters") or [])))
    return sorted(out, key=lambda m: m.id)


def test(ep: Endpoint, model: str, max_tokens: int = 0, temperature: float | None = None) -> str:
    """A tiny request with the chosen settings: the reply, or raises with what went wrong."""
    text, usage = chat(ep, "Reply in JSON.", 'Reply with {"ok": true}.', model, timeout=60, json_mode=True,
                       max_tokens=max_tokens, temperature=temperature)
    return f"{usage['model']} replied “{text.strip()[:40]}”."
