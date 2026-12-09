"""Errors shared by all CredChain agents.

Each error carries the HTTP status, a stable machine-readable `code` and
whether retrying later may help, so the Flask API and the CredChain server can
pass a clear, specific error to the user instead of a generic failure.
"""
from typing import Optional


class AgentError(Exception):
    status = 500
    code = "agent_error"
    retryable = False

    def __init__(self, message: str, *, retry_after: Optional[str] = None):
        super().__init__(message)
        self.message = message
        self.retry_after = retry_after

    def to_dict(self):
        return {"error": self.message, "code": self.code, "retryable": self.retryable}


class InsufficientData(AgentError):
    """Too little data to analyse; no LLM call is made."""
    status, code = 422, "insufficient_data"


# ---- LLM errors -------------------------------------------------------------

class LLMError(AgentError):
    status, code = 502, "llm_error"


class LLMNotConfigured(LLMError):
    status, code = 503, "llm_not_configured"


class LLMAuthFailed(LLMError):
    status, code = 503, "llm_auth_failed"


class LLMRateLimited(LLMError):
    status, code, retryable = 429, "llm_rate_limited", True


class LLMUnavailable(LLMError):
    """Network failure, timeout, overload or a server-side error at the provider."""
    status, code, retryable = 503, "llm_unavailable", True


class LLMRequestRejected(LLMError):
    """The provider rejected the request (bad request, unknown model, no permission):
    a configuration problem on our side, so retrying won't help."""
    status, code = 502, "llm_request_rejected"


class LLMRefused(LLMError):
    status, code = 422, "llm_refused"


class LLMInvalidOutput(LLMError):
    """Reply was cut off or did not match the schema. The agent retries these."""
    status, code, retryable = 502, "llm_invalid_output", True
