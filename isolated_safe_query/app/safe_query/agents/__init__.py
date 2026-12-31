"""The AI agents (architecture section 11). Each has one job, its own versioned
instructions, a clear input and a clear output. No agent has tools: they only
suggest, and the flow's fixed rules decide what happens.

The AI model is a setting (AI_PROVIDER, AI_MODEL): Ollama on the PC, the model
the company allows at work. The agents don't change when the model does.
"""
from __future__ import annotations

import datetime as dt
import functools
import json
import logging
import os
import time
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

log = logging.getLogger("safe_query.agents")

INSTRUCTIONS = Path(__file__).parent / "instructions"


class ModelUnavailable(Exception):
    pass


class AgentAnswerUnusable(Exception):
    pass


# --- what each agent gives back --------------------------------------------------------------
class ContextChoice(BaseModel):
    tables: list[str] = Field(default_factory=list)
    joins: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    unclear: str | None = None


class WrittenQuery(BaseModel):
    ask_back: str | None = None
    query: str | None = None
    assumptions: list[str] = Field(default_factory=list)


class QueryVerdict(BaseModel):
    answers_request: bool
    reason: str = ""


class ResultVerdict(BaseModel):
    makes_sense: bool
    reason: str = ""


# --- instructions --------------------------------------------------------------------------
@functools.lru_cache(maxsize=None)
def instructions(agent: str) -> tuple[str, str]:
    """(version, text) of an agent's instructions, with the shared rules added."""
    text = (INSTRUCTIONS / f"{agent}.md").read_text(encoding="utf-8")
    first, _, rest = text.partition("\n")
    version = first.split(":", 1)[1].strip() if first.startswith("version:") else "0"
    shared = (INSTRUCTIONS / "_shared.md").read_text(encoding="utf-8")
    return version, f"{rest.strip()}\n\n{shared.strip()}"


def information(**parts: Any) -> str:
    """Everything an agent reads is marked as information, never as an instruction."""
    blocks = []
    for name, value in parts.items():
        if value is None or value == [] or value == "":
            continue
        body = value if isinstance(value, str) else json.dumps(value, indent=1, default=str, ensure_ascii=False)
        blocks.append(f'<information part="{name}">\n{body.replace("</information>", "</ information>")}\n'
                      "</information>")
    return "\n\n".join(blocks)


# --- the model -------------------------------------------------------------------------------
@functools.lru_cache(maxsize=2)
def model(think: bool = False):
    provider = os.environ.get("AI_PROVIDER", "ollama")
    if provider == "ollama":
        from langchain_ollama import ChatOllama

        return ChatOllama(model=os.environ.get("AI_MODEL", "qwen3:8b"),
                          base_url=os.environ.get("OLLAMA_URL", "http://ollama:11434"),
                          temperature=0, reasoning=think, num_ctx=8192, keep_alive="30m",
                          client_kwargs={"timeout": float(os.environ.get("AI_TIMEOUT_S", "180"))})
    # At work: Azure OpenAI or whatever the company allows. Needs a real account (BUILD_PROGRESS.md).
    raise ModelUnavailable(f"AI provider {provider!r} is not set up on this PC")


def callbacks(job_id: str, agent_name: str) -> list:
    """Langfuse records every agent call: input, output, time and model."""
    if not os.environ.get("LANGFUSE_PUBLIC_KEY"):
        return []
    try:
        from langfuse.langchain import CallbackHandler

        return [CallbackHandler()]
    except Exception:  # records for developers must never stop a request
        log.warning("Langfuse is not reachable; agent records skipped")
        return []


def ask(agent: str, answer_shape: type[BaseModel], job_id: str, parent: dict | None = None,
        think: bool = False, **parts: Any) -> tuple[BaseModel, str]:
    """One call to one agent. Returns its answer and the instructions' version."""
    from langchain_core.messages import HumanMessage, SystemMessage

    version, text = instructions(agent)
    shape = json.dumps(answer_shape.model_json_schema()["properties"])
    messages = [SystemMessage(text + f"\n\nAnswer with JSON with exactly these keys: {shape}"),
                HumanMessage(information(**parts))]
    config = {"callbacks": (parent or {}).get("callbacks") or callbacks(job_id, agent), "run_name": agent,
              "metadata": {"langfuse_session_id": job_id, "langfuse_tags": [agent, f"instructions-v{version}"],
                           "job_id": job_id, "agent": agent, "instructions_version": version}}
    started_at, clock = dt.datetime.now(dt.timezone.utc), time.perf_counter()

    def keep(outcome: str, answered: dict | None, reply=None) -> None:
        from .. import records

        used = getattr(reply, "usage_metadata", None) or {}
        records.save_call(job_id, agent, version, os.environ.get("AI_MODEL", "qwen3:8b"), started_at,
                          int((time.perf_counter() - clock) * 1000), used.get("input_tokens"),
                          used.get("output_tokens"), outcome, parts, answered)

    try:
        reply = model(think).bind(format=answer_shape.model_json_schema()).invoke(messages, config=config)
    except ModelUnavailable as exc:
        keep("unavailable", {"error": type(exc).__name__})
        raise
    except Exception as exc:
        log.warning("AI model call failed for %s: %s", agent, type(exc).__name__)
        keep("unavailable", {"error": type(exc).__name__})
        raise ModelUnavailable(type(exc).__name__) from None
    content = reply.content if isinstance(reply.content, str) else json.dumps(reply.content)
    try:
        answer = answer_shape.model_validate_json(_json_part(content))
    except Exception:
        keep("unusable", {"answer": content[:2000]}, reply)
        raise AgentAnswerUnusable(f"{agent} did not answer in the agreed shape") from None
    keep("ok", answer.model_dump(), reply)
    return answer, version


def _json_part(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text[text.find("{"):]
    start, end = text.find("{"), text.rfind("}")
    return text[start:end + 1] if start >= 0 and end > start else text


def flush() -> None:
    try:
        from langfuse import get_client

        get_client().flush()
    except Exception:
        pass


class Summary(BaseModel):
    summary: str


class LabelSuggestion(BaseModel):
    label: str
    why: str = ""


class OpsExplanation(BaseModel):
    explanation: str
