"""Bring-your-own-key AI: requests to an OpenAI-compatible endpoint (a local stand-in), and routing."""
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from abridgeit import ai, planner
from abridgeit.settings import Settings


class _Fake(BaseHTTPRequestHandler):
    seen: list = []
    status = 200
    refuse: set = set()          # parameters the "model" rejects with a 400
    reason = "stop"

    def log_message(self, *a):
        pass

    def _send(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self._send(200, {"data": [{"id": "b/model", "context_length": 200000,
                                   "pricing": {"prompt": "0.000003", "completion": "0.000015"}},
                                  {"id": "a/small"}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _Fake.seen.append((self.headers.get("Authorization"), body))
        if _Fake.status != 200:
            return self._send(_Fake.status, {"error": {"message": "Invalid API key"}})
        if "response_format" in body and "response_format" in _Fake.refuse:
            return self._send(400, {"error": {"message": "response_format is not supported by this model"}})
        if "max_tokens" in body and "max_tokens" in _Fake.refuse:
            return self._send(400, {"error": {"message": "Unsupported parameter: 'max_tokens'. Use "
                                                         "'max_completion_tokens' instead."}})
        if "temperature" in body and "temperature" in _Fake.refuse:
            return self._send(400, {"error": {"message": "Unsupported value: 'temperature'"}})
        self._send(200, {"model": body["model"],
                         "choices": [{"message": {"content": '{"ok": true}'}, "finish_reason": _Fake.reason}],
                         "usage": {"prompt_tokens": 12, "completion_tokens": 3, "cost": 0.0004}})


@pytest.fixture
def server():
    srv = HTTPServer(("127.0.0.1", 0), _Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    _Fake.seen, _Fake.status, _Fake.refuse, _Fake.reason = [], 200, set(), "stop"
    ai._NO_JSON.clear()
    ai._COMPLETION_TOKENS.clear()
    yield f"http://127.0.0.1:{srv.server_address[1]}/v1"
    srv.shutdown()


def test_chat_and_models(server):
    ep = ai.Endpoint("openai", server, "sk-test")
    text, usage = ai.chat(ep, "sys", "hello", "b/model")
    assert text == '{"ok": true}'
    assert usage == {"model": "b/model", "input_tokens": 12, "output_tokens": 3, "cost_usd": 0.0004}
    auth, body = _Fake.seen[0]
    assert auth == "Bearer sk-test"
    assert body["messages"][0] == {"role": "system", "content": "sys"} and "usage" not in body
    found = ai.models(ep)
    assert [m.id for m in found] == ["a/small", "b/model"]
    assert found[1].context == 200000 and found[1].prompt_price == 3.0
    assert "200k context" in found[1].label()


def test_errors(server):
    _Fake.status = 401
    with pytest.raises(RuntimeError, match="401.*API key.*Invalid API key"):
        ai.chat(ai.Endpoint("openai", server, "bad"), "s", "p", "m")
    with pytest.raises(RuntimeError, match="No model"):
        ai.chat(ai.Endpoint("openai", server, "k"), "s", "p", "")


def test_routing(server, monkeypatch):
    s = Settings(ai_provider="openai", api_base=server, api_model="b/model", api_pass_model="")
    monkeypatch.setattr(Settings, "load", classmethod(lambda cls: s))
    monkeypatch.setattr(ai, "get_key", lambda p: "sk-env")
    assert s.chapter_model() == s.pass_model() == "b/model"
    logged = []
    assert planner.ask_claude("p", s.chapter_model(), "chapter plan", "ch01", logged.append) == '{"ok": true}'
    assert logged[0]["provider"] == "openai" and logged[0]["cost_usd"] == 0.0004
    s.ai_provider = "claude"
    assert s.chapter_model() == "opus" and s.pass_model() == "sonnet"
    s.set_pass_model("haiku")
    assert s.book_pass_model == "haiku" and s.api_pass_model == ""


@pytest.mark.skipif(os.name != "nt", reason="Windows Credential Manager")
def test_credential_store():
    target = "AbridgeIt/pytest"
    try:
        ai._cred_write(target, "sk-é-123")
        assert ai._cred_read(target) == "sk-é-123"
    finally:
        ai._cred_delete(target)
    assert ai._cred_read(target) == ""


def test_json_mode_and_tuning(server):
    ep = ai.Endpoint("openai", server, "k")
    ai.chat(ep, "s", "p", "m")                                   # nothing extra unless asked
    assert not {"response_format", "max_tokens", "temperature"} & set(_Fake.seen[-1][1])
    ai.chat(ep, "s", "p", "m", json_mode=True, max_tokens=8000, temperature=0.4)
    body = _Fake.seen[-1][1]
    assert body["response_format"] == {"type": "json_object"} and body["max_tokens"] == 8000
    assert body["temperature"] == 0.4


def test_refusals_fall_back(server):
    ep = ai.Endpoint("openai", server, "k")
    _Fake.refuse = {"response_format", "max_tokens"}
    assert ai.chat(ep, "s", "p", "m", json_mode=True, max_tokens=500)[0] == '{"ok": true}'
    body = _Fake.seen[-1][1]
    assert "response_format" not in body and body["max_completion_tokens"] == 500
    n = len(_Fake.seen)
    ai.chat(ep, "s", "p", "m", json_mode=True, max_tokens=500)       # remembered: one request, no refusals
    assert len(_Fake.seen) == n + 1
    _Fake.refuse = {"temperature"}
    with pytest.raises(RuntimeError, match="Reset to defaults"):
        ai.chat(ep, "s", "p", "m", temperature=0.3)


def test_cut_off(server):
    _Fake.reason = "length"
    with pytest.raises(RuntimeError, match="cut off.*1,000 max output tokens"):
        ai.chat(ai.Endpoint("openai", server, "k"), "s", "p", "m", max_tokens=1000)


def test_openrouter_json_only_where_supported(monkeypatch):
    ep = ai.Endpoint("openrouter", "https://openrouter.example/api/v1", "k")
    monkeypatch.setitem(ai._PARAMS, ep.base, {"a/json": {"response_format"}, "b/plain": {"temperature"}})
    sent = []
    monkeypatch.setattr(ai, "_request", lambda ep, path, body, timeout=60: (
        sent.append(dict(body)), {"choices": [{"message": {"content": "{}"}}]})[1])
    ai.chat(ep, "s", "p", "a/json", json_mode=True)
    ai.chat(ep, "s", "p", "b/plain", json_mode=True)
    assert "response_format" in sent[0] and "response_format" not in sent[1]
    assert sent[0]["usage"] == {"include": True}


def test_style_guide_asks_for_prose(monkeypatch):
    s = Settings(ai_provider="openai", api_base="http://x/v1", api_model="m", api_temperature=-1.0)
    monkeypatch.setattr(Settings, "load", classmethod(lambda cls: s))
    got = []
    monkeypatch.setattr(ai, "chat", lambda *a, **k: (got.append(k), ("guide", {"model": "m"}))[1])
    planner.ask_claude("p", "m", json_reply=False)
    planner.ask_claude("p", "m")
    assert got[0]["json_mode"] is False and got[1]["json_mode"] is True
    assert got[1]["temperature"] is None and got[1]["max_tokens"] == 0
