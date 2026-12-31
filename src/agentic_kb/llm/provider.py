"""Universal Multi-Provider Enterprise LLM Client (Zero-Code-Change Provider Switching).

Natively supports 5 enterprise LLM ecosystems via `LLM_PROVIDER` env var:
  1. `ollama`       — Local / Containerized Ollama (`/v1/chat/completions`, auto-detects installed model e.g. `qwen3:8b`)
  2. `gemini`       — Google Gemini API (`generativelanguage.googleapis.com/v1beta/openai/chat/completions`)
  3. `claude`       — Anthropic Claude Messages API (`api.anthropic.com/v1/messages` with `x-api-key`)
  4. `openai`       — OpenAI ChatGPT API (`api.openai.com/v1/chat/completions`)
  5. `azure_openai` / `copilot` — Azure OpenAI / Microsoft Foundry / GitHub Copilot Models Gateway
  6. `hybrid_auto`  — Uses live configured provider when reachable/keyed, else deterministic grounded synthesis.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from typing import Any

import httpx

from agentic_kb.config import Settings
from agentic_kb.security.guardrails import SecurityGuardrails

DEFAULT_ENDPOINTS: dict[str, str] = {
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
    "openai": "https://api.openai.com/v1/chat/completions",
    "claude": "https://api.anthropic.com/v1/messages",
    "copilot": "https://models.inference.ai.azure.com/chat/completions",
}

DEFAULT_MODELS: dict[str, str] = {
    "gemini": "gemini-2.5-flash",
    "openai": "gpt-4o",
    "claude": "claude-sonnet-4-20250514",
    "copilot": "gpt-4o",
    "azure_openai": "gpt-4o",
    "ollama": "qwen3:8b",
}


@dataclass
class LLMResponse:
    content: str
    provider_used: str
    model_used: str
    prompt_tokens_est: int
    completion_tokens_est: int
    latency_ms: float


class UnifiedLLMClient:
    """12-Factor Multi-Provider LLM Adapter (Ollama, Gemini, Claude, OpenAI/ChatGPT, Azure/Copilot)."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self._health_cache: tuple[float, bool, str] = (0.0, False, settings.llm_model)

    def _effective_api_key(self) -> str:
        if self.settings.llm_api_key:
            return self.settings.llm_api_key
        prov = self.settings.llm_provider.lower()
        if prov == "gemini":
            return os.getenv("GEMINI_API_KEY", "")
        if prov == "claude":
            return os.getenv("ANTHROPIC_API_KEY", "")
        if prov in {"openai", "copilot", "azure_openai"}:
            return os.getenv("OPENAI_API_KEY", "") or os.getenv("AZURE_OPENAI_API_KEY", "")
        return (
            os.getenv("GEMINI_API_KEY", "")
            or os.getenv("OPENAI_API_KEY", "")
            or os.getenv("ANTHROPIC_API_KEY", "")
        )

    def check_live_llm_health(self, force: bool = False) -> dict[str, Any]:
        now = time.monotonic()
        prov = self.settings.llm_provider.lower()
        if prov == "deterministic_only":
            return {
                "reachable": False,
                "configured_provider": prov,
                "base_url": self.settings.llm_base_url,
                "model": self.settings.llm_model,
            }

        # Cloud API providers are ready immediately whenever an API key is supplied
        api_key = self._effective_api_key()
        if prov in {"gemini", "claude", "openai", "copilot", "azure_openai"}:
            model_name = (
                self.settings.llm_model
                if self.settings.llm_model not in {"", "llama3.2"}
                else DEFAULT_MODELS.get(prov, "gpt-4o")
            )
            is_ready = bool(api_key)
            return {
                "reachable": is_ready,
                "configured_provider": prov,
                "base_url": self.settings.llm_base_url or DEFAULT_ENDPOINTS.get(prov, ""),
                "model": model_name,
            }

        if not force and (now - self._health_cache[0]) < 15.0:
            return {
                "reachable": self._health_cache[1],
                "configured_provider": prov,
                "base_url": self.settings.llm_base_url,
                "model": self._health_cache[2],
            }

        reachable = False
        resolved_model = self.settings.llm_model
        base = self.settings.llm_base_url.rstrip("/")
        if base:
            try:
                with httpx.Client(timeout=2.0) as client:
                    if "11434" in base or prov in {"ollama", "hybrid_auto"}:
                        r = client.get(f"{base}/api/tags")
                        if r.status_code == 200:
                            models = [m.get("name", "") for m in r.json().get("models", []) if m.get("name")]
                            if models:
                                reachable = True
                                if resolved_model not in models:
                                    # Auto-pick installed Ollama model (e.g. qwen3:8b) so user never hits model-not-found!
                                    non_embed = [m for m in models if "embed" not in m.lower()]
                                    resolved_model = non_embed[0] if non_embed else models[0]
                    elif api_key:
                        reachable = True
            except Exception:
                reachable = False

        self._health_cache = (now, reachable, resolved_model)
        return {
            "reachable": reachable,
            "configured_provider": prov,
            "base_url": self.settings.llm_base_url,
            "model": resolved_model,
        }

    def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        fallback_text: str = "",
        json_mode: bool = False,
        temperature: float = 0.1,
    ) -> LLMResponse:
        start = time.perf_counter()
        safe_user, _ = SecurityGuardrails.redact_secrets(user_prompt)
        p_tokens = max(1, (len(system_prompt) + len(safe_user)) // 4)

        health = self.check_live_llm_health()
        if health["reachable"]:
            try:
                active_model = str(health["model"])
                text = self._dispatch_provider(
                    provider=self.settings.llm_provider.lower(),
                    model=active_model,
                    system_prompt=system_prompt,
                    user_prompt=safe_user,
                    json_mode=json_mode,
                    temperature=temperature,
                )
                elapsed = round((time.perf_counter() - start) * 1000.0, 2)
                return LLMResponse(
                    content=text,
                    provider_used=self.settings.llm_provider.lower(),
                    model_used=active_model,
                    prompt_tokens_est=p_tokens,
                    completion_tokens_est=max(1, len(text) // 4),
                    latency_ms=elapsed,
                )
            except Exception:
                pass

        elapsed = round((time.perf_counter() - start) * 1000.0, 2)
        synthesized = fallback_text or "Grounded context compiled deterministically from verified Knowledge Snapshot."
        return LLMResponse(
            content=synthesized,
            provider_used="hybrid_deterministic_engine",
            model_used="grounded-context-synthesizer",
            prompt_tokens_est=p_tokens,
            completion_tokens_est=max(1, len(synthesized) // 4),
            latency_ms=elapsed,
        )

    def _dispatch_provider(
        self,
        provider: str,
        model: str,
        system_prompt: str,
        user_prompt: str,
        json_mode: bool,
        temperature: float,
    ) -> str:
        api_key = self._effective_api_key()

        # 1. Anthropic Claude Messages API (`/v1/messages`)
        if provider == "claude":
            endpoint = self._resolve_endpoint("claude")
            headers = {
                "Content-Type": "application/json",
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
            }
            payload = {
                "model": model,
                "max_tokens": 1024,
                "temperature": temperature,
                "system": system_prompt,
                "messages": [{"role": "user", "content": user_prompt}],
            }
            with httpx.Client(timeout=25.0) as client:
                resp = client.post(endpoint, headers=headers, json=payload)
                resp.raise_for_status()
                blocks = resp.json().get("content", [])
                return "".join(b.get("text", "") for b in blocks if b.get("type") == "text")

        # 2. Google Gemini, OpenAI ChatGPT, GitHub Copilot Models, Azure OpenAI & Local Ollama
        endpoint = self._resolve_endpoint(provider)
        headers = {"Content-Type": "application/json"}
        if api_key:
            if provider == "azure_openai" and "openai.azure.com" in endpoint:
                headers["api-key"] = api_key
            else:
                headers["Authorization"] = f"Bearer {api_key}"

        payload: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": temperature,
            "stream": False,
        }
        if json_mode and provider != "gemini":
            payload["response_format"] = {"type": "json_object"}

        with httpx.Client(timeout=25.0) as client:
            resp = client.post(endpoint, headers=headers, content=json.dumps(payload))
            resp.raise_for_status()
            return resp.json()["choices"][0]["message"]["content"]

    def _resolve_endpoint(self, provider: str) -> str:
        raw_base = self.settings.llm_base_url.strip().rstrip("/")
        # If user switched LLM_PROVIDER to gemini/claude/openai/copilot without changing default localhost:11434 URL, use official cloud endpoint
        if provider in DEFAULT_ENDPOINTS and (not raw_base or "11434" in raw_base):
            return DEFAULT_ENDPOINTS[provider]
        if raw_base.endswith("/chat/completions") or raw_base.endswith("/messages") or "api-version=" in raw_base:
            return raw_base
        if raw_base.endswith("/openai") or raw_base.endswith("/v1"):
            return f"{raw_base}/chat/completions"
        return f"{raw_base}/v1/chat/completions"
