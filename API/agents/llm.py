"""Shared Claude access for all CredChain agents.

Every agent calls `structured_call`, which returns a validated Pydantic object
or raises one of the LLM errors in agents/errors.py. Nothing is silently
replaced: if Claude can't answer, the caller gets a specific error.

Configuration (environment variables, or API/.env):
  ANTHROPIC_API_KEY    Claude API key (or sign in with `ant auth login`)
  AGENT_MODEL          default claude-opus-5-5
  AGENT_EFFORT         low | medium | high | xhigh | max (default high)
  AGENT_LLM_TIMEOUT    seconds per request (default 120)
"""
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Optional, Type, TypeVar

import anthropic
import pydantic
from dotenv import load_dotenv

from .errors import (LLMAuthFailed, LLMInvalidOutput, LLMNotConfigured, LLMRateLimited,
                     LLMRefused, LLMRequestRejected, LLMUnavailable)

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

log = logging.getLogger("credchain.agents")

DEFAULT_MODEL = "claude-opus-5-5"
DEFAULT_EFFORT = "high"
# Models that accept the server-side refusal fallback (`fallbacks: "default"`).
FALLBACK_CAPABLE = {"claude-opus-5-5", "claude-opus-5", "claude-fable-5-2", "claude-fable-5-1", "claude-sonnet-5-5"}
FALLBACK_BETA = "server-side-fallback-2026-07-01"

T = TypeVar("T", bound=pydantic.BaseModel)


@dataclass
class LLMResult:
    output: Any
    model: str
    request_id: Optional[str]
    usage: Dict[str, Any] = field(default_factory=dict)


def model_name() -> str:
    return os.getenv("AGENT_MODEL", DEFAULT_MODEL).strip()


_client: Optional[anthropic.Anthropic] = None


def _get_client() -> anthropic.Anthropic:
    global _client
    if _client is None:
        try:
            # Resolves ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN or an `ant auth login` profile.
            client = anthropic.Anthropic(timeout=float(os.getenv("AGENT_LLM_TIMEOUT", "120")), max_retries=2)
        except anthropic.AnthropicError as e:
            raise LLMNotConfigured(f"Claude client could not be created: {e}") from e
        # Without credentials the SDK only fails when a request is built (with a
        # plain TypeError), so check up front and report it clearly.
        if client.api_key is None and client.auth_token is None and client.credentials is None:
            raise LLMNotConfigured("AI analysis is not configured: set ANTHROPIC_API_KEY or run `ant auth login`")
        _client = client
    return _client


def structured_call(*, system: str, prompt: str, output_model: Type[T],
                    effort: Optional[str] = None, max_tokens: int = 16000) -> LLMResult:
    """One Claude request whose reply is validated against `output_model`.
    The SDK already retries connection errors, 429s and 5xx twice."""
    client = _get_client()
    model = model_name()
    extra: Dict[str, Any] = {}
    if model in FALLBACK_CAPABLE:
        # If a safety classifier declines, the API retries on a suitable model.
        extra = {"betas": [FALLBACK_BETA], "fallbacks": "default"}

    try:
        response = client.beta.messages.parse(
            model=model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": prompt}],
            output_config={"effort": effort or os.getenv("AGENT_EFFORT", DEFAULT_EFFORT)},
            output_format=output_model,
            **extra,
        )
    except anthropic.AuthenticationError as e:
        raise LLMAuthFailed("Claude rejected the credentials: check ANTHROPIC_API_KEY") from e
    except anthropic.PermissionDeniedError as e:
        raise LLMRequestRejected(f"The Claude API key lacks permission: {e.message}") from e
    except anthropic.NotFoundError as e:
        raise LLMRequestRejected(f"Claude model '{model}' was not found: check AGENT_MODEL") from e
    except anthropic.RateLimitError as e:
        raise LLMRateLimited("Claude rate limit reached; try again shortly",
                             retry_after=e.response.headers.get("retry-after")) from e
    except anthropic.BadRequestError as e:
        raise LLMRequestRejected(f"Claude rejected the request: {e.message}") from e
    except anthropic.APIStatusError as e:  # 5xx, 529 overloaded, other statuses
        if e.status_code >= 500:
            raise LLMUnavailable(f"Claude is temporarily unavailable (HTTP {e.status_code})") from e
        raise LLMRequestRejected(f"Claude API error {e.status_code}: {e.message}") from e
    except anthropic.APITimeoutError as e:
        raise LLMUnavailable("Claude did not respond in time") from e
    except anthropic.APIConnectionError as e:
        raise LLMUnavailable("Could not reach the Claude API") from e
    except pydantic.ValidationError as e:
        # The SDK parses before we can read stop_reason, so this also covers replies cut off at max_tokens.
        raise LLMInvalidOutput("Claude's reply was incomplete or did not match the analysis schema") from e

    if response.stop_reason == "refusal":
        category = getattr(response.stop_details, "category", None) if response.stop_details else None
        raise LLMRefused(f"Claude declined to analyse this profile (category: {category})")
    if response.stop_reason == "max_tokens":
        raise LLMInvalidOutput("Claude's reply was cut off before it finished")
    if response.parsed_output is None:
        raise LLMInvalidOutput("Claude's reply did not match the analysis schema")

    usage = {"input_tokens": response.usage.input_tokens, "output_tokens": response.usage.output_tokens}
    log.info("LLM call ok: model=%s request_id=%s usage=%s", response.model, response._request_id, usage)
    return LLMResult(output=response.parsed_output, model=response.model,
                     request_id=response._request_id, usage=usage)
