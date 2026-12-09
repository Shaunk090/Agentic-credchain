"""Shared state for the credit-assessment workflow.

Every node reads the applicant's data from `input` and writes its outcome to
`results[<step>]`. Decision nodes append to `decisions` (where the workflow
went and why), and the final branch sets `review`. Parallel steps write to
`results`, `trace` and `decisions` at the same time, so those use reducers
that merge writes instead of overwriting them.
"""
import operator
from typing import Annotated, Any, Dict, List, Literal, Optional, TypedDict

from pydantic import BaseModel, ConfigDict, Field

from agents.fraud_detection.schemas import Submission

Step = Literal["financial_analysis", "fraud_check", "ml_score", "fraud_investigation", "credit_risk", "recommendation"]
STEPS: List[str] = ["financial_analysis", "fraud_check", "ml_score", "fraud_investigation", "credit_risk", "recommendation"]
CacheableStep = Literal["financial_analysis", "fraud_check", "fraud_investigation", "credit_risk", "recommendation"]  # ml_score is cheap: always recomputed

StepStatus = Literal["generated", "reused", "failed", "skipped"]


class WorkflowInput(BaseModel):
    """Applicant information plus any earlier agent outputs the caller has cached."""
    model_config = ConfigDict(extra="ignore")

    platform: Optional[str] = None
    submission: Submission
    history: List[Submission] = Field(default_factory=list)  # earlier submissions, most recent first
    # Previous outputs by step, reused unless the step is listed in `refresh`.
    cached: Dict[CacheableStep, Dict[str, Any]] = Field(default_factory=dict)
    refresh: List[Step] = Field(default_factory=list)


class StepResult(TypedDict, total=False):
    status: StepStatus
    output: Optional[Dict[str, Any]]   # the agent's full result (None if failed or skipped)
    error: Optional[Dict[str, Any]]    # {code, message, retryable, http_status} when it failed
    reason: Optional[str]              # why it was skipped
    duration_ms: int
    complete: bool                     # credit_risk / recommendation: every input was available


class Decision(TypedDict):
    node: str            # the decision node
    route: str           # where the workflow went next
    reasons: List[str]   # why


def merge_dicts(left: Optional[Dict], right: Optional[Dict]) -> Dict:
    return {**(left or {}), **(right or {})}


class WorkflowState(TypedDict, total=False):
    input: WorkflowInput
    error: Optional[Any]                                   # an AgentError that stops the whole workflow
    results: Annotated[Dict[str, StepResult], merge_dicts]
    decisions: Annotated[List[Decision], operator.add]
    trace: Annotated[List[Dict[str, Any]], operator.add]   # execution log, in completion order
    review: Dict[str, Any]                                 # human-review case, or "ready for decision"
    report: Dict[str, Any]
