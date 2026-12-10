"""Credit Risk Assessment Agent - LangGraph workflow.

  check_input -> compute_metrics -> llm_assessment -> review -> finalize
                                       ^    |           |
                                       |    +--(error)--> END (raises)
                                       +-- retry once with feedback

Inputs include the outputs of the Financial Analysis Agent, the Fraud
Detection Agent and the Random Forest credit score (any may be missing).

- compute_metrics: exact repayment-capacity and income-stability figures.
- llm_assessment: the LLM weighs the figures and the other components'
  outputs and returns a structured credit risk assessment.
- review: evidence must point to available figures or component outputs;
  areas without data must say so; missing components must be acknowledged;
  and the suggested action must respect the fraud check (medium suspicion
  needs conditions, high needs human review). Problems go back once. If the
  action still ignores the fraud check after the retry, it is set to
  "needs_review": a safety guard that never lets AI wave an application
  through past a fraud flag.
"""
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, TypedDict

from langgraph.graph import END, START, StateGraph

from .. import llm
from ..errors import AgentError, LLMInvalidOutput
from .metrics import check_sufficient, compute_metrics, known_limitations, resolve_ref
from .prompts import SYSTEM_PROMPT, build_user_prompt
from .schemas import CreditMetrics, CreditRiskAssessment, CreditRiskProfile

AGENT_NAME = "credit-risk"
AGENT_VERSION = "1.0"
MAX_LLM_ATTEMPTS = 2

# Figures each area needs; if none are available the area must be "insufficient_data".
SECTION_INPUTS = {
    "repayment_capacity": ["emi_headroom", "disposable_income"],
    "income_stability": ["monthly_income", "income_variation", "employment_duration_years", "weekly_hours", "platform_rating"],
    "obligations": ["total_monthly_dues"],
    "repayment_behaviour": ["late_payment_ratio"],
}
# Suggested actions allowed for each fraud suspicion level.
ALLOWED_ACTIONS = {
    "high": {"needs_review", "not_recommended"},
    "medium": {"proceed_with_conditions", "needs_review", "not_recommended"},
}


class AgentState(TypedDict, total=False):
    profile: CreditRiskProfile
    metrics: CreditMetrics
    limitations: List[str]
    report: Optional[CreditRiskAssessment]
    attempts: int
    reviewer_feedback: str
    error: Optional[AgentError]
    llm_meta: Dict[str, Any]
    warnings: List[str]
    notes: List[str]
    result: Dict[str, Any]


def _fraud_level(state: AgentState) -> Optional[str]:
    fc = state["profile"].upstream.fraud_check
    return fc.suspicion_level if fc else None


# ---------------------------------------------------------------- nodes


def check_input_node(state: AgentState) -> AgentState:
    try:
        check_sufficient(state["profile"])
    except AgentError as e:
        return {"error": e}
    return {"attempts": 0, "warnings": [], "error": None}


def compute_metrics_node(state: AgentState) -> AgentState:
    return {"metrics": compute_metrics(state["profile"]), "limitations": known_limitations(state["profile"])}


def llm_assessment_node(state: AgentState) -> AgentState:
    attempts = state.get("attempts", 0) + 1
    prompt = build_user_prompt(state["profile"], state["metrics"], state["limitations"], state.get("reviewer_feedback", ""))
    try:
        res = llm.structured_call(system=SYSTEM_PROMPT, prompt=prompt, output_model=CreditRiskAssessment)
    except LLMInvalidOutput as e:
        if attempts < MAX_LLM_ATTEMPTS:
            return {"attempts": attempts, "report": None, "reviewer_feedback": f"{e.message}. Return the complete assessment."}
        return {"attempts": attempts, "error": e}
    except AgentError as e:
        return {"attempts": attempts, "error": e}

    meta = dict(state.get("llm_meta") or {})
    meta.update(model=res.model, request_id=res.request_id)
    prev = meta.get("usage", {})
    meta["usage"] = {k: prev.get(k, 0) + res.usage.get(k, 0) for k in ("input_tokens", "output_tokens")}
    return {"attempts": attempts, "report": res.output, "llm_meta": meta, "reviewer_feedback": ""}


def find_issues(state: AgentState) -> List[str]:
    report, metrics, profile = state["report"], state["metrics"], state["profile"]
    u = profile.upstream
    issues = []
    for n, f in enumerate(report.risk_factors, 1):
        bad = [r for r in f.evidence if not resolve_ref(profile, metrics, r)]
        if bad:
            issues.append(f"Risk factor {n} ('{f.factor}') cites {', '.join(bad)}, which are not available "
                          "metrics or component outputs.")
        if not f.evidence:
            issues.append(f"Risk factor {n} ('{f.factor}') has no evidence.")
    if not report.risk_factors:
        issues.append("No risk factors were given.")
    for section, inputs in SECTION_INPUTS.items():
        assessed = getattr(report, section).assessment
        if assessed != "insufficient_data" and not any(getattr(metrics, f) is not None for f in inputs):
            issues.append(f"The {section} area is rated '{assessed}' but its data ({', '.join(inputs)}) "
                          "is missing; use 'insufficient_data'.")
    missing = [k for k in ("financial_analysis", "fraud_check", "ml_credit_score") if getattr(u, k) is None]
    if missing and not report.data_limitations:
        issues.append(f"{', '.join(missing)} unavailable but data_limitations is empty.")
    if len(missing) < 3 and not report.use_of_other_assessments.strip():
        issues.append("use_of_other_assessments is empty although other component outputs were provided.")
    level = _fraud_level(state)
    if level in ALLOWED_ACTIONS and report.suggested_action not in ALLOWED_ACTIONS[level]:
        issues.append(f"The fraud check found {level} suspicion, so suggested_action must be one of "
                      f"{', '.join(sorted(ALLOWED_ACTIONS[level]))}, not '{report.suggested_action}'.")
    return issues


def review_node(state: AgentState) -> AgentState:
    issues = find_issues(state)
    if not issues:
        return {"reviewer_feedback": ""}
    if state["attempts"] < MAX_LLM_ATTEMPTS:
        return {"reviewer_feedback": "\n".join(f"- {i}" for i in issues)}

    report, metrics, profile = state["report"], state["metrics"], state["profile"]
    # A citation of an unavailable figure is fully fixed by removing it below,
    # so it becomes a note; anything else stays a warning (and means review).
    cosmetic = [i for i in issues if i.startswith("Risk factor") and " cites " in i]
    warnings = list(state.get("warnings", [])) + [f"Unresolved after review: {i}" for i in issues if i not in cosmetic]
    notes = list(state.get("notes", [])) + [f"Removed after review: {i}" for i in cosmetic]
    factors = [f.model_copy(update={"evidence": [r for r in f.evidence if resolve_ref(profile, metrics, r)]})
               for f in report.risk_factors]
    update: Dict[str, Any] = {"risk_factors": factors}
    level = _fraud_level(state)
    if level in ALLOWED_ACTIONS and report.suggested_action not in ALLOWED_ACTIONS[level]:
        update["suggested_action"] = "needs_review"
        warnings.append(f"Suggested action changed from '{report.suggested_action}' to 'needs_review' "
                        f"because the fraud check found {level} suspicion.")
    return {"report": report.model_copy(update=update), "reviewer_feedback": "", "warnings": warnings, "notes": notes}


def finalize_node(state: AgentState) -> AgentState:
    u = state["profile"].upstream
    return {"result": {
        "assessment": state["report"].model_dump(),
        "metrics": state["metrics"].model_dump(),
        "limitations": state["limitations"],
        "inputs_used": {
            "financial_analysis": u.financial_analysis is not None,
            "fraud_check": u.fraud_check is not None,
            "ml_credit_score": u.ml_credit_score,
            "earlier_submissions": len(state["profile"].history),
            "unavailable": u.unavailable,
        },
        "warnings": state.get("warnings", []),
        "notes": state.get("notes", []),  # minor fixes made automatically; they don't need human review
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
    return "llm_assessment" if state.get("report") is None else "review"


def route_after_review(state: AgentState) -> str:
    return "llm_assessment" if state.get("reviewer_feedback") else "finalize"


def build_graph():
    g = StateGraph(AgentState)
    g.add_node("check_input", check_input_node)
    g.add_node("compute_metrics", compute_metrics_node)
    g.add_node("llm_assessment", llm_assessment_node)
    g.add_node("review", review_node)
    g.add_node("finalize", finalize_node)

    g.add_edge(START, "check_input")
    g.add_conditional_edges("check_input", route_after_check, ["compute_metrics", END])
    g.add_edge("compute_metrics", "llm_assessment")
    g.add_conditional_edges("llm_assessment", route_after_llm, ["llm_assessment", "review", END])
    g.add_conditional_edges("review", route_after_review, ["llm_assessment", "finalize"])
    g.add_edge("finalize", END)
    return g.compile()


GRAPH = build_graph()


def run(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Validate the payload and run the agent.
    Raises pydantic.ValidationError for malformed input and AgentError
    (InsufficientData or an LLM error) when no assessment can be produced."""
    profile = CreditRiskProfile.model_validate(payload)
    state = GRAPH.invoke({"profile": profile})
    if state.get("error"):
        raise state["error"]
    return state["result"]
