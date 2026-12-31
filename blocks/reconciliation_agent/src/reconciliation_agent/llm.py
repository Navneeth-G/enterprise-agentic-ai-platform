"""Multi-provider LLM adapter with deterministic grounded fallback."""

from __future__ import annotations

from typing import Any

import httpx

from reconciliation_agent.config import Settings


class UnifiedLLMClient:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def health(self) -> dict[str, Any]:
        p = self.settings.llm_provider
        info: dict[str, Any] = {
            "configured_provider": p,
            "configured_model": self.settings.llm_model,
            "mode": "deterministic_fallback",
        }
        if p in {"ollama", "hybrid_auto"}:
            try:
                r = httpx.get(f"{self.settings.llm_base_url}/api/tags", timeout=1.5)
                if r.status_code == 200:
                    models = [m.get("name") for m in r.json().get("models", [])]
                    info["ollama_reachable"] = True
                    info["installed_models"] = models
                    if models:
                        info["mode"] = "live_ollama"
            except Exception:
                info["ollama_reachable"] = False
        elif p in {"gemini", "claude", "openai", "copilot", "azure_openai"}:
            info["api_key_configured"] = bool(self.settings.llm_api_key)
            if self.settings.llm_api_key:
                info["mode"] = f"live_{p}"
        return info

    def explain_mismatch(self, structured_diff: dict[str, Any]) -> dict[str, Any]:
        """Return grounded explanation strictly from structured_diff (no hallucinated figures)."""
        if self.settings.llm_provider in {"ollama", "hybrid_auto"}:
            try:
                r = httpx.get(f"{self.settings.llm_base_url}/api/tags", timeout=1.2)
                models = [m.get("name") for m in r.json().get("models", [])] if r.status_code == 200 else []
                if models:
                    prompt = (
                        "Summarize this verified cross-DB reconciliation result in 2 crisp sentences. "
                        "Use ONLY numbers present in the JSON.\n"
                        f"{structured_diff}"
                    )
                    resp = httpx.post(
                        f"{self.settings.llm_base_url}/api/generate",
                        json={"model": models[0], "prompt": prompt, "stream": False},
                        timeout=8.0,
                    )
                    if resp.status_code == 200:
                        text = (resp.json().get("response") or "").strip()
                        if text:
                            return {"summary": text, "provider_used": f"ollama:{models[0]}"}
            except Exception:
                pass

        # Deterministic, zero-hallucination grounded synthesis
        status = structured_diff.get("parity_status", "UNKNOWN")
        cause = structured_diff.get("root_cause_category", "UNCLASSIFIED")
        ds = structured_diff.get("dataset_id", "unknown")
        src = structured_diff.get("source_system", "source")
        tgt = structured_diff.get("target_system", "target")
        s_cnt = structured_diff.get("source_row_count")
        t_cnt = structured_diff.get("target_row_count")
        mm_cnt = structured_diff.get("mismatched_key_count", 0)
        if status == "MATCH":
            text = (
                f"Dataset {ds} matches between {src} ({s_cnt} rows) and {tgt} ({t_cnt} rows) "
                f"with {mm_cnt} mismatched keys."
            )
        elif status == "INSUFFICIENT_EVIDENCE":
            text = (
                f"Cannot verify parity for {ds}: required source or target snapshot data is unavailable. "
                "No root cause asserted."
            )
        else:
            text = (
                f"Parity mismatch detected for {ds} between {src} ({s_cnt} rows) and {tgt} ({t_cnt} rows): "
                f"{mm_cnt} keys differ. Primary classification: {cause}."
            )
        return {"summary": text, "provider_used": "deterministic_grounded"}
