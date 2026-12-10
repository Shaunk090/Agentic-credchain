"""Financial Analysis Agent - LangGraph workflow.

  check_input -> compute_metrics -> assess_data_quality -> llm_analysis -> review -> finalize
                                                               ^    |         |
                                                               |    +--(error)--> END (raises)
                                                               +-- retry once with feedback

- check_input: refuses profiles with no financial data (no LLM call).
- compute_metrics / assess_data_quality: exact figures and data gaps.
- llm_analysis: the LLM analyses the profile and returns structured insights.
  A cut-off or malformed reply is retried once; other failures end the run
  with a specific error (see agents/errors.py).
- review: checks the analysis is grounded in the data - it must not cite
  figures that are missing, must not judge a section it has no data for, and
  must acknowledge missing data. Problems go back to the LLM once as feedback.
"""
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, TypedDict

from langgraph.graph import END, START, StateGraph

from .. import llm
from ..errors import AgentError, LLMInvalidOutput
from .metrics import assess_data_quality, check_sufficient, compute_metrics
from .prompts import SYSTEM_PROMPT, build_user_prompt
from .schemas import DataQuality, FinancialInsights, FinancialMetrics, FinancialProfile

AGENT_NAME = "financial-analysis"
AGENT_VERSION = "2.0"
MAX_LLM_ATTEMPTS = 2

# Which figures each section needs; if all are missing the section must be "insufficient_data".
SECTION_INPUTS = {
    "income": ["monthly_income"],
    "debt_and_obligations": ["total_monthly_dues"],
    "payment_history": ["late_payment_ratio"],
    "employment_stability": ["employment_duration_years", "weekly_hours", "platform_rating"],
}


class AgentState(TypedDict, total=False):
    profile: FinancialProfile
    metrics: FinancialMetrics
    quality: DataQuality
    insights: FinancialInsights
    attempts: int
    reviewer_feedback: str
    error: Optional[AgentError]
    llm_meta: Dict[str, Any]
    warnings: List[str]
    result: Dict[str, Any]


def _available(state: AgentState, field: str) -> bool:
    if field == "platform":
        return bool(state["profile"].platform)
    if field == "dues":
        return bool(state["profile"].dues)
    return getattr(state["metrics"], field) is not None


# ---------------------------------------------------------------- nodes


def check_input_node(state: AgentState) -> AgentState:
    try:
        check_sufficient(state["profile"])
    except AgentError as e:
        return {"error": e}
    return {"attempts": 0, "warnings": [], "error": None}


def compute_metrics_node(state: AgentState) -> AgentState:
    return {"metrics": compute_metrics(state["profile"])}


def assess_data_quality_node(state: AgentState) -> AgentState:
    return {"quality": assess_data_quality(state["profile"])}


def llm_analysis_node(state: AgentState) -> AgentState:
    attempts = state.get("attempts", 0) + 1
    prompt = build_user_prompt(state["profile"], state["metrics"], state["quality"],
                               state.get("reviewer_feedback", ""))
    try:
        res = llm.structured_call(system=SYSTEM_PROMPT, prompt=prompt, output_model=FinancialInsights)
    except LLMInvalidOutput as e:
        if attempts < MAX_LLM_ATTEMPTS:
            return {"attempts": attempts, "reviewer_feedback": f"{e.message}. Return the complete analysis.",
                    "insights": None}
        return {"attempts": attempts, "error": e}
    except AgentError as e:
        return {"attempts": attempts, "error": e}

    meta = dict(state.get("llm_meta") or {})
    meta.update(model=res.model, request_id=res.request_id)
    prev = meta.get("usage", {})
    meta["usage"] = {k: prev.get(k, 0) + res.usage.get(k, 0) for k in ("input_tokens", "output_tokens")}
    return {"attempts": attempts, "insights": res.output, "llm_meta": meta, "reviewer_feedback": ""}


def find_grounding_issues(state: AgentState) -> List[str]:
    insights, quality = state["insights"], state["quality"]
    issues = []
    for i, obs in enumerate(insights.key_observations, 1):
        missing = [f for f in obs.evidence if not _available(state, f)]
        if missing:
            issues.append(f"Key observation {i} ('{obs.observation}') cites {', '.join(missing)}, "
                          "which is not available (null) for this applicant.")
    for section, inputs in SECTION_INPUTS.items():
        assessed = getattr(insights, section).assessment
        if assessed != "insufficient_data" and not any(_available(state, f) for f in inputs):
            issues.append(f"The {section} section is rated '{assessed}' but its data "
                          f"({', '.join(inputs)}) is missing; use 'insufficient_data'.")
    if not insights.key_observations:
        issues.append("No key observations were given.")
    if quality.missing_fields and not insights.data_limitations:
        issues.append(f"Data is missing ({', '.join(quality.missing_fields)}) but data_limitations is empty.")
    return issues


def review_node(state: AgentState) -> AgentState:
    issues = find_grounding_issues(state)
    if not issues:
        return {"reviewer_feedback": ""}
    if state["attempts"] < MAX_LLM_ATTEMPTS:
        return {"reviewer_feedback": "\n".join(f"- {i}" for i in issues)}

    # Still not fully grounded after a retry: keep the analysis, drop citations of
    # missing figures and tell the caller what could not be resolved.
    insights = state["insights"]
    cleaned = [o.model_copy(update={"evidence": [f for f in o.evidence if _available(state, f)]})
               for o in insights.key_observations]
    warnings = list(state.get("warnings", [])) + [f"Unresolved after review: {i}" for i in issues]
    return {"insights": insights.model_copy(update={"key_observations": cleaned}),
            "reviewer_feedback": "", "warnings": warnings}


def finalize_node(state: AgentState) -> AgentState:
    return {"result": {
        "insights": state["insights"].model_dump(),
        "metrics": state["metrics"].model_dump(),
        "data_quality": state["quality"].model_dump(),
        "warnings": state.get("warnings", []),
        "meta": {
            "agent": AGENT_NAME,
            "version": AGENT_VERSION,
            "source": "llm",
            "run_id": uuid.uuid4().hex,  # unique per run: identifies the exact version used downstream
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "llm_attempts": state["attempts"],
            **state.get("llm_meta", {}),
        },
    }}


# ---------------------------------------------------------------- routing


def route_after_check(state: AgentState) -> str:
    return END if state.get("error") else "compute_metrics"


def route_after_llm(state: AgentState) -> str:
    if state.get("error"):
        return END
    if state.get("insights") is None:  # malformed reply, retrying
        return "llm_analysis"
    return "review"


def route_after_review(state: AgentState) -> str:
    return "llm_analysis" if state.get("reviewer_feedback") else "finalize"


def build_graph():
    g = StateGraph(AgentState)
    g.add_node("check_input", check_input_node)
    g.add_node("compute_metrics", compute_metrics_node)
    g.add_node("assess_data_quality", assess_data_quality_node)
    g.add_node("llm_analysis", llm_analysis_node)
    g.add_node("review", review_node)
    g.add_node("finalize", finalize_node)

    g.add_edge(START, "check_input")
    g.add_conditional_edges("check_input", route_after_check, ["compute_metrics", END])
    g.add_edge("compute_metrics", "assess_data_quality")
    g.add_edge("assess_data_quality", "llm_analysis")
    g.add_conditional_edges("llm_analysis", route_after_llm, ["llm_analysis", "review", END])
    g.add_conditional_edges("review", route_after_review, ["llm_analysis", "finalize"])
    g.add_edge("finalize", END)
    return g.compile()


GRAPH = build_graph()


def run(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Validate the payload and run the agent.
    Raises pydantic.ValidationError for malformed input and AgentError
    (InsufficientData or an LLM error) when no analysis can be produced."""
    profile = FinancialProfile.model_validate(payload)
    state = GRAPH.invoke({"profile": profile})
    if state.get("error"):
        raise state["error"]
    return state["result"]
