"""Shared LLM access for all CredChain agents, using Groq.

Every agent calls `structured_call`, which returns a validated Pydantic object
or raises one of the LLM errors in agents/errors.py. Nothing is silently
replaced: if the model can't answer, the caller gets a specific error.

Configuration (environment variables, or API/.env):
  GROQ_API_KEY       your Groq API key (required)
  GROQ_MODEL         model to use (default below; must support JSON mode)
  AGENT_LLM_TIMEOUT  seconds per request (default 120)
"""
import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Optional, Type, TypeVar

import groq
import pydantic
from dotenv import load_dotenv

from .errors import (LLMAuthFailed, LLMInvalidOutput, LLMNotConfigured, LLMRateLimited,
                     LLMRefused, LLMRequestRejected, LLMUnavailable)

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

log = logging.getLogger("credchain.agents")

DEFAULT_MODEL = "openai/gpt-oss-120b"

T = TypeVar("T", bound=pydantic.BaseModel)


@dataclass
class LLMResult:
    output: Any
    model: str
    request_id: Optional[str]
    usage: Dict[str, Any] = field(default_factory=dict)


def model_name() -> str:
    return (os.getenv("GROQ_MODEL") or "").strip() or DEFAULT_MODEL  # empty "GROQ_MODEL=" means default


_client: Optional[groq.Groq] = None


def _get_client() -> groq.Groq:
    global _client
    if _client is None:
        if not os.getenv("GROQ_API_KEY"):
            raise LLMNotConfigured("AI analysis is not configured: set GROQ_API_KEY in API/.env")
        try:
            _client = groq.Groq(timeout=float(os.getenv("AGENT_LLM_TIMEOUT") or 120), max_retries=2)
        except groq.GroqError as e:
            raise LLMNotConfigured(f"Groq client could not be created: {e}") from e
    return _client


def _schema_instructions(output_model: Type[T]) -> str:
    return ("\n\nRespond with a single JSON object only, no other text. It must match this JSON schema "
            "exactly (all required fields, allowed values only):\n"
            + json.dumps(output_model.model_json_schema(), separators=(",", ":")))


def structured_call(*, system: str, prompt: str, output_model: Type[T], max_tokens: int = 8000, **_ignored) -> LLMResult:
    """One model request whose reply is validated against `output_model`.
    The SDK already retries connection errors, 429s and 5xx twice."""
    client = _get_client()
    model = model_name()
    try:
        response = client.chat.completions.create(
            model=model,
            max_completion_tokens=max_tokens,
            temperature=0.2,
            response_format={"type": "json_object"},
            messages=[{"role": "system", "content": system + _schema_instructions(output_model)},
                      {"role": "user", "content": prompt}],
        )
    except groq.AuthenticationError as e:
        raise LLMAuthFailed("Groq rejected the API key: check GROQ_API_KEY") from e
    except groq.PermissionDeniedError as e:
        raise LLMRequestRejected(f"The Groq API key lacks permission: {e.message}") from e
    except groq.NotFoundError as e:
        raise LLMRequestRejected(f"Groq model '{model}' was not found: check GROQ_MODEL") from e
    except groq.RateLimitError as e:
        raise LLMRateLimited("Groq rate limit reached; try again shortly",
                             retry_after=e.response.headers.get("retry-after")) from e
    except groq.BadRequestError as e:
        if "json_validate_failed" in str(e.message) or "json" in str(getattr(e, "body", "") or "").lower():
            raise LLMInvalidOutput("The model's reply was not valid JSON") from e
        raise LLMRequestRejected(f"Groq rejected the request: {e.message}") from e
    except groq.APIStatusError as e:  # 5xx, 503 over capacity, other statuses
        if e.status_code >= 500:
            raise LLMUnavailable(f"Groq is temporarily unavailable (HTTP {e.status_code})") from e
        raise LLMRequestRejected(f"Groq API error {e.status_code}: {e.message}") from e
    except groq.APITimeoutError as e:
        raise LLMUnavailable("Groq did not respond in time") from e
    except groq.APIConnectionError as e:
        raise LLMUnavailable("Could not reach the Groq API") from e

    choice = response.choices[0]
    if choice.finish_reason == "length":
        raise LLMInvalidOutput("The model's reply was cut off before it finished")
    if choice.finish_reason == "content_filter":
        raise LLMRefused("The model declined to analyse this profile")
    try:
        parsed = output_model.model_validate_json(choice.message.content or "")
    except pydantic.ValidationError as e:
        raise LLMInvalidOutput("The model's reply did not match the analysis schema") from e

    usage = {"input_tokens": getattr(response.usage, "prompt_tokens", 0) or 0,
             "output_tokens": getattr(response.usage, "completion_tokens", 0) or 0}
    log.info("LLM call ok: model=%s id=%s usage=%s", response.model, response.id, usage)
    return LLMResult(output=parsed, model=response.model, request_id=response.id, usage=usage)
