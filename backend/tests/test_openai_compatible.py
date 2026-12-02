"""Tests for the generic OpenAI-compatible provider path (Groq, OpenRouter, custom).

All HTTP is mocked: no real keys or network needed.
"""
import os, sys, asyncio
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

import httpx
import pytest

from backend.app.core.config import settings
from backend.app.providers import base as providers_base
from backend.app.providers.base import LLMProviderService


class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self._payload


class _FakeClient:
    """Captures the request and returns a canned OpenAI-shaped response."""
    last = {}

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, json=None, headers=None):
        _FakeClient.last = {"url": url, "json": json, "headers": headers}
        return _FakeResponse({
            "choices": [{"message": {"content": "compat-ok"}}],
            "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
        })


def _run(coro):
    return asyncio.run(coro)


@pytest.fixture
def svc(monkeypatch):
    monkeypatch.setattr(httpx, "AsyncClient", _FakeClient)

    async def no_db(self, provider_name):
        return "", None, None

    monkeypatch.setattr(LLMProviderService, "_resolve_provider_config", no_db)
    monkeypatch.setattr(settings, "GROQ_API_KEY", "gsk_test_key", raising=False)
    monkeypatch.setattr(settings, "OPENROUTER_API_KEY", "or_test_key", raising=False)
    monkeypatch.setattr(settings, "MOCK_LLM", False, raising=False)
    return LLMProviderService()


def test_groq_routes_to_groq_endpoint_with_defaults(svc):
    completion, tokens, latency = _run(svc.execute("hello", "groq", "default"))
    assert completion == "compat-ok"
    assert tokens == {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18}
    assert _FakeClient.last["url"] == "https://api.groq.com/openai/v1/chat/completions"
    assert _FakeClient.last["headers"]["Authorization"] == "Bearer gsk_test_key"
    assert _FakeClient.last["json"]["model"] == "llama-3.3-70b-versatile"


def test_groq_explicit_model_passes_through(svc):
    _run(svc.execute("hello", "groq", "mixtral-8x7b-32768"))
    assert _FakeClient.last["json"]["model"] == "mixtral-8x7b-32768"
    # and it must NOT have been misrouted to Ollama because of the llama-style name
    assert "groq.com" in _FakeClient.last["url"]


def test_openrouter_uses_openrouter_endpoint(svc):
    completion, _, _ = _run(svc.execute("hello", "openrouter", "default"))
    assert completion == "compat-ok"
    assert _FakeClient.last["url"] == "https://openrouter.ai/api/v1/chat/completions"
    assert _FakeClient.last["headers"]["Authorization"] == "Bearer or_test_key"
    assert _FakeClient.last["json"]["model"] == "meta-llama/llama-3.3-70b-instruct:free"


def test_custom_provider_uses_db_base_url_and_model(monkeypatch, svc):
    async def with_db(self, provider_name):
        assert provider_name == "vllm-local"
        return "db-secret", "https://vllm.internal:8000/v1/", "qwen2.5-7b"

    monkeypatch.setattr(LLMProviderService, "_resolve_provider_config", with_db)
    completion, _, _ = _run(svc.execute("hello", "vllm-local", "default"))
    assert completion == "compat-ok"
    assert _FakeClient.last["url"] == "https://vllm.internal:8000/v1/chat/completions"
    assert _FakeClient.last["headers"]["Authorization"] == "Bearer db-secret"
    assert _FakeClient.last["json"]["model"] == "qwen2.5-7b"


def test_no_key_falls_back_to_simulated(monkeypatch, svc):
    monkeypatch.setattr(settings, "GROQ_API_KEY", "", raising=False)
    completion, tokens, latency = _run(svc.execute("hello", "groq", "default"))
    # simulated fallback: no HTTP call was made for this request
    assert completion and "compat-ok" not in completion
    assert tokens["total_tokens"] >= 1


def test_openai_and_ollama_paths_unchanged(monkeypatch, svc):
    """Existing providers must keep their original routing."""
    called = {}

    async def fake_openai(self, prompt, model, temperature, max_tokens):
        called["openai"] = model
        return "o", {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}

    async def fake_ollama(self, prompt, model, temperature, max_tokens):
        called["ollama"] = model
        return "l", {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}

    monkeypatch.setattr(LLMProviderService, "_call_openai", fake_openai)
    monkeypatch.setattr(LLMProviderService, "_call_ollama", fake_ollama)
    _run(svc.execute("hello", "openai", "default"))
    _run(svc.execute("hello", "ollama", "default"))
    assert called == {"openai": "default", "ollama": "default"}
