import time
import logging
from typing import Dict, Any, Tuple, Optional
import httpx
from sqlalchemy import text
from ..core.config import settings
from ..core.crypto import decrypt_secret
from ..database.session import AsyncSessionLocal

logger = logging.getLogger("sentra.providers")

# Built-in defaults for known OpenAI-compatible providers:
# name -> (base_url, default_model, env var for the key)
OPENAI_COMPATIBLE_PROVIDERS: Dict[str, Tuple[str, str, str]] = {
    "groq": ("https://api.groq.com/openai/v1", "llama-3.3-70b-versatile", "GROQ_API_KEY"),
    "openrouter": ("https://openrouter.ai/api/v1", "meta-llama/llama-3.3-70b-instruct:free", "OPENROUTER_API_KEY"),
}


class LLMProviderService:
    """
    Unified client abstraction across Google Gemini, OpenAI, Ollama,
    and Anthropic Claude, resolving encrypted API keys from Supabase DB
    first with graceful fallback to .env or simulated inference.
    """

    def __init__(self):
        self.timeout = 20.0
        # Short-lived cache for the Ollama /api/tags probe so the fallback
        # walk and the Providers page do not hammer a local daemon.
        self._ollama_tags_cache: Tuple[float, str, Optional[list]] = (0.0, "", None)

    async def ollama_installed_models(self, base_url: str) -> Optional[list]:
        """Names of models installed on the Ollama daemon at base_url.
        Returns None when the daemon is unreachable (e.g. backend not running
        on the user's machine). Cached for 30 seconds."""
        base_url = (base_url or "").rstrip("/")
        now = time.time()
        cached_at, cached_base, cached_models = self._ollama_tags_cache
        if cached_base == base_url and now - cached_at < 30.0:
            return cached_models
        models: Optional[list] = None
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                resp = await client.get(f"{base_url}/api/tags")
                resp.raise_for_status()
                data = resp.json()
                models = [m.get("name", "") for m in data.get("models", []) if m.get("name")]
        except Exception:
            models = None
        self._ollama_tags_cache = (now, base_url, models)
        return models

    async def _resolve_provider_config(self, provider_name: str) -> Tuple[str, Optional[str], Optional[str]]:
        """Return (api_key, base_url, default_model) from DB (decrypted) or fallback."""
        try:
            async with AsyncSessionLocal() as db:
                res = await db.execute(
                    text("SELECT api_key_encrypted, base_url, default_model FROM public.llm_providers WHERE name = :n LIMIT 1;"),
                    {"n": provider_name.lower()},
                )
                row = res.fetchone()
                if row:
                    db_key = decrypt_secret(row[0] or "") if row[0] else ""
                    db_url = row[1]
                    db_model = row[2]
                    if db_key or db_url or db_model:
                        return db_key, db_url, db_model
        except Exception:
            pass
        return "", None, None

    async def execute(
        self,
        prompt: str,
        provider: str,
        model: str,
        temperature: float = 0.7,
        max_tokens: int = 1000,
    ) -> Tuple[str, Dict[str, int], float]:
        """
        Executes prompt on selected provider or falls back gracefully.
        Returns: (completion_text, token_counts, latency_ms)
        """
        start = time.perf_counter()
        provider_lower = provider.lower()
        result: Optional[Tuple[str, Dict[str, int]]] = None

        from ..core.config import settings as _settings
        if getattr(_settings, "MOCK_LLM", False):
            completion, tokens, latency_ms = self._simulated_fallback(prompt, provider, model, start)
            return completion, tokens, round(latency_ms, 2)

        try:
            if provider_lower in OPENAI_COMPATIBLE_PROVIDERS:
                # Explicit OpenAI-compatible provider (groq, openrouter, ...) - checked
                # first so e.g. a llama model on Groq is not misrouted to Ollama.
                result = await self._call_openai_compatible(provider_lower, prompt, model, temperature, max_tokens)
            elif provider_lower in ("google", "gemini") or "gemini" in model.lower():
                result = await self._call_google(prompt, model, temperature, max_tokens)
            elif provider_lower == "openai" or "gpt" in model.lower():
                result = await self._call_openai(prompt, model, temperature, max_tokens)
            elif provider_lower == "ollama" or "llama" in model.lower():
                result = await self._call_ollama(prompt, model, temperature, max_tokens)
            elif provider_lower == "anthropic" or "claude" in model.lower():
                result = await self._call_anthropic(prompt, model, temperature, max_tokens)
            elif provider_lower not in ("default", "auto", ""):
                # Any other explicitly registered provider (custom row with base_url/key)
                # is treated as an OpenAI-compatible endpoint.
                result = await self._call_openai_compatible(provider_lower, prompt, model, temperature, max_tokens)
        except Exception as exc:
            # Never log the exception verbatim: httpx messages include the request
            # URL, which carries the provider API key in the query string.
            safe_exc = str(exc).split(" for url")[0]
            logger.warning(f"Error calling {provider} ({model}): {safe_exc}. Falling back to simulated inference.")
            result = None

        if result is not None:
            completion, tokens = result
            latency_ms = (time.perf_counter() - start) * 1000.0
            return completion, tokens, round(latency_ms, 2)

        # Graceful simulated fallback
        completion, tokens, latency_ms = self._simulated_fallback(prompt, provider, model, start)
        return completion, tokens, round(latency_ms, 2)

    async def _call_google(
        self, prompt: str, model: str, temperature: float, max_tokens: int
    ) -> Optional[Tuple[str, Dict[str, int]]]:
        db_key, _, db_model = await self._resolve_provider_config("gemini")
        api_key = (db_key or settings.GEMINI_API_KEY).strip()
        if not api_key:
            return None

        resolved_default = db_model or "gemini-3.5-flash-lite"
        gemini_model = model if (model and model != "default" and ("gemini" in model or model == db_model)) else resolved_default
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{gemini_model}:generateContent?key={api_key}"

        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": float(temperature),
                "maxOutputTokens": int(max_tokens),
            },
        }

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(url, json=payload)
            resp.raise_for_status()
            data = resp.json()

            candidates = data.get("candidates", [])
            if not candidates:
                return None

            parts = candidates[0].get("content", {}).get("parts", [])
            completion = "".join([p.get("text", "") for p in parts])

            usage = data.get("usageMetadata", {})
            prompt_tokens = usage.get("promptTokenCount", max(1, len(prompt.split()) * 4 // 3))
            completion_tokens = usage.get("candidatesTokenCount", max(1, len(completion.split()) * 4 // 3))
            total_tokens = usage.get("totalTokenCount", prompt_tokens + completion_tokens)

            tokens = {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": total_tokens,
            }
            return completion, tokens

    async def _call_openai(
        self, prompt: str, model: str, temperature: float, max_tokens: int
    ) -> Optional[Tuple[str, Dict[str, int]]]:
        db_key, db_url, db_model = await self._resolve_provider_config("openai")
        api_key = (db_key or settings.OPENAI_API_KEY).strip()
        if not api_key:
            return None

        url = f"{(db_url or 'https://api.openai.com/v1').rstrip('/')}/chat/completions"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        resolved_default = db_model or "gpt-4o-mini"
        openai_model = model if (model and model != "default" and ("gpt" in model or model == db_model)) else resolved_default
        payload = {
            "model": openai_model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": float(temperature),
            "max_tokens": int(max_tokens),
        }

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()

            choices = data.get("choices", [])
            if not choices:
                return None

            completion = choices[0].get("message", {}).get("content", "")
            usage = data.get("usage", {})
            prompt_tokens = usage.get("prompt_tokens", max(1, len(prompt.split()) * 4 // 3))
            completion_tokens = usage.get("completion_tokens", max(1, len(completion.split()) * 4 // 3))
            total_tokens = usage.get("total_tokens", prompt_tokens + completion_tokens)

            tokens = {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": total_tokens,
            }
            return completion, tokens



    async def provider_available(self, provider_name: str) -> bool:
        """True when the provider has a usable key/endpoint (DB config first, then env).
        Used by the gateway to skip keyless providers before falling back to simulation."""
        n = (provider_name or "").lower()
        if n in ("google", "gemini"):
            db_key, _, _ = await self._resolve_provider_config("gemini")
            return bool((db_key or settings.GEMINI_API_KEY).strip())
        if n == "openai":
            db_key, _, _ = await self._resolve_provider_config("openai")
            return bool((db_key or settings.OPENAI_API_KEY).strip())
        if n == "anthropic":
            db_key, _, _ = await self._resolve_provider_config("anthropic")
            return bool((db_key or settings.ANTHROPIC_API_KEY).strip())
        if n == "ollama":
            _, db_url, _ = await self._resolve_provider_config("ollama")
            base_url = db_url or settings.OLLAMA_BASE_URL
            if not base_url:
                return False
            # Ollama needs no key, but it is only "available" when the daemon
            # actually answers - on hosted deployments (e.g. Railway)
            # localhost:11434 does not exist, and the fallback chain must skip it.
            return (await self.ollama_installed_models(base_url)) is not None
        default_url, _, env_var = OPENAI_COMPATIBLE_PROVIDERS.get(n, (None, None, ""))
        db_key, db_url, _ = await self._resolve_provider_config(n)
        env_key = getattr(settings, env_var, "") if env_var else ""
        return bool(((db_key or env_key or "").strip()) and (db_url or default_url))

    async def _call_openai_compatible(
        self, provider_name: str, prompt: str, model: str, temperature: float, max_tokens: int
    ) -> Optional[Tuple[str, Dict[str, int]]]:
        """Call any OpenAI-compatible /chat/completions endpoint (Groq, OpenRouter,
        vLLM, LM Studio, ...). Key/base_url/model resolve from the encrypted DB row
        first, then from the built-in defaults and env vars."""
        default_url, default_model, env_var = OPENAI_COMPATIBLE_PROVIDERS.get(
            provider_name, (None, None, "")
        )
        db_key, db_url, db_model = await self._resolve_provider_config(provider_name)
        env_key = getattr(settings, env_var, "") if env_var else ""
        api_key = (db_key or env_key or "").strip()
        base_url = db_url or default_url
        if not api_key or not base_url:
            return None

        url = f"{base_url.rstrip('/')}/chat/completions"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        resolved_model = (
            model
            if (model and model != "default")
            else (db_model or default_model or "")
        )
        if not resolved_model:
            return None
        payload = {
            "model": resolved_model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": float(temperature),
            "max_tokens": int(max_tokens),
        }

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()

            choices = data.get("choices", [])
            if not choices:
                return None
            completion = choices[0].get("message", {}).get("content", "")
            usage = data.get("usage", {})
            prompt_tokens = usage.get("prompt_tokens", max(1, len(prompt.split()) * 4 // 3))
            completion_tokens = usage.get("completion_tokens", max(1, len(completion.split()) * 4 // 3))
            total_tokens = usage.get("total_tokens", prompt_tokens + completion_tokens)
            tokens = {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": total_tokens,
            }
            return completion, tokens

    async def _call_ollama(
        self, prompt: str, model: str, temperature: float, max_tokens: int
    ) -> Optional[Tuple[str, Dict[str, int]]]:
        _, db_url, db_model = await self._resolve_provider_config("ollama")
        base_url = (db_url or settings.OLLAMA_BASE_URL).rstrip("/")
        url = f"{base_url}/api/chat"

        installed = await self.ollama_installed_models(base_url)
        if installed is None:
            # Daemon unreachable: fall back to the next provider / simulated
            # output instead of hanging on a dead localhost port.
            return None

        requested = model if (model and model != "default") else ""
        if requested and requested in installed:
            ollama_model = requested
        elif db_model and db_model in installed:
            ollama_model = db_model
        elif installed:
            # Router placeholders like "llama3-8b-local" rarely match a pulled
            # tag exactly - use the first model the user actually installed.
            ollama_model = installed[0]
        else:
            # Ollama is up but has no models pulled yet.
            return None

        payload = {
            "model": ollama_model,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
            "options": {
                "temperature": float(temperature),
                "num_predict": int(max_tokens),
            },
        }

        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.post(url, json=payload)
            resp.raise_for_status()
            data = resp.json()

            completion = data.get("message", {}).get("content", "")
            prompt_tokens = data.get("prompt_eval_count", max(1, len(prompt.split()) * 4 // 3))
            completion_tokens = data.get("eval_count", max(1, len(completion.split()) * 4 // 3))
            tokens = {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
            }
            return completion, tokens

    async def _call_anthropic(
        self, prompt: str, model: str, temperature: float, max_tokens: int
    ) -> Optional[Tuple[str, Dict[str, int]]]:
        db_key, _, db_model = await self._resolve_provider_config("anthropic")
        api_key = (db_key or settings.ANTHROPIC_API_KEY).strip()
        if not api_key:
            return None

        url = "https://api.anthropic.com/v1/messages"
        headers = {
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        resolved_default = db_model or "claude-3-5-sonnet-20241022"
        anthropic_model = model if (model and model != "default" and ("claude" in model or model == db_model)) else resolved_default
        payload = {
            "model": anthropic_model,
            "max_tokens": int(max_tokens),
            "temperature": float(temperature),
            "messages": [{"role": "user", "content": prompt}],
        }

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()

            content_blocks = data.get("content", [])
            completion = "".join([c.get("text", "") for c in content_blocks if c.get("type") == "text"])

            usage = data.get("usage", {})
            prompt_tokens = usage.get("input_tokens", max(1, len(prompt.split()) * 4 // 3))
            completion_tokens = usage.get("output_tokens", max(1, len(completion.split()) * 4 // 3))
            tokens = {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
            }
            return completion, tokens

    def _simulated_fallback(
        self, prompt: str, provider: str, model: str, start_time: float
    ) -> Tuple[str, Dict[str, int], float]:
        clean_snippet = prompt.strip()[:80]
        if len(prompt.strip()) > 80:
            clean_snippet += "..."

        completion = (
            f"[SIMULATED RESPONSE - no live LLM provider answered for {provider.upper()} ({model}). "
            f"Add an API key for this provider on the Providers page or in .env to get real model output.]\n\n"
            f"The Sentra pipeline itself worked: the prompt passed the security scan and routing selected "
            f"{provider.upper()} ({model}), but the provider call did not complete.\n\n"
            f"Query context: \"{clean_snippet}\""
        )

        prompt_tokens = max(1, len(prompt.split()) * 4 // 3)
        completion_tokens = max(25, len(completion.split()) * 4 // 3)
        tokens = {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        }

        # Real measured time only (no artificial padding), so benchmarks are not distorted.
        latency_ms = (time.perf_counter() - start_time) * 1000.0

        return completion, tokens, latency_ms

llm_service = LLMProviderService()
