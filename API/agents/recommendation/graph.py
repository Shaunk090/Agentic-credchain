"""Recommendation Agent - LangGraph workflow.

  check_input -> llm_report -> review -> finalize
                     ^    |        |
                     |    +--(error)--> END (raises)
                     +-- retry once with feedback

review checks the report is:
- consistent with the routing (a case sent to human review is never
  recommended for approval) and with the credit risk assessment;
- sourced: every point names components that actually produced output;
- free of invented scores: any credit-score number other than the model's is
  rejected, because the score must come from the Random Forest model only.
Still inconsistent after a retry: the recommendation becomes
"refer_for_human_review" and invented score numbers are removed.

finalize attaches the model's score exactly as computed, beside (never inside)
the LLM's report.
"""
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, TypedDict

from langgraph.graph import END, START, StateGraph

from .. import llm
from ..errors import AgentError, InsufficientData, LLMInvalidOutput
from .prompts import SYSTEM_PROMPT, build_user_prompt
from .schemas import CreditAssessmentReport, RecommendationInput

AGENT_NAME = "recommendation"
AGENT_VERSION = "1.0"
MAX_LLM_ATTEMPTS = 2

COMPONENTS = ["financial_analysis", "fraud_check", "fraud_investigation", "credit_risk"]
REVIEW_RECOMMENDATIONS = {"refer_for_human_review", "decline"}
# Allowed recommendations for the credit risk agent's suggested action (when not routed to review).
ALLOWED_BY_CREDIT_ACTION = {
    "proceed": {"approve", "approve_with_conditions", "decline"},
    "proceed_with_conditions": {"approve_with_conditions", "decline"},
    "needs_review": {"refer_for_human_review", "decline"},
    "not_recommended": {"refer_for_human_review", "decline"},
}
# A 3-digit number on the 300-900 credit-score scale written near the word
# "score" - but not money (INR 600, Rs 600, ₹600) or part of a bigger figure (1,500).
_NUM = (r"(?<![\d,.₹])(?<!INR )(?<!Rs )(?<!Rs\. )"
        r"([3-9]\d{2})(?![\d,]|\.\d)(?!\s*(?:%|hours|days|years|months))")
_SCORE_NEAR = re.compile(rf"(?i)\bscor\w*\b[^.;\n]{{0,40}}?{_NUM}|{_NUM.replace('([3-9]', '(?P<after>[3-9]')}[^.;\n]{{0,20}}?\bscor\w*\b")


def _num(m) -> int:
    return int(m.group(1) or m.group("after"))


class AgentState(TypedDict, total=False):
    input: RecommendationInput
    report: Optional[CreditAssessmentReport]
    attempts: int
    reviewer_feedback: str
    error: Optional[AgentError]
    llm_meta: Dict[str, Any]
    warnings: List[str]
    result: Dict[str, Any]


def _available_sources(inp: RecommendationInput) -> set:
    sources = {c for c in COMPONENTS if getattr(inp, c) is not None} | {"routing"}
    if inp.ml_credit_score is not None:
        sources.add("ml_credit_score")
    return sources


def _allowed(inp: RecommendationInput) -> Optional[set]:
    if inp.routing.required:
        return REVIEW_RECOMMENDATIONS
    action = (inp.credit_risk or {}).get("suggested_action")
    return ALLOWED_BY_CREDIT_ACTION.get(action)


def _texts(value, path=""):
    """Every string in the report, with its location."""
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from _texts(v, f"{path}.{k}" if path else k)
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from _texts(v, f"{path}[{i}]")


def _invented_scores(report: CreditAssessmentReport, inp: RecommendationInput) -> List[str]:
    real = round(inp.ml_credit_score.value) if inp.ml_credit_score else None
    found = []
    for where, text in _texts(report.model_dump()):
        for m in _SCORE_NEAR.finditer(text):
            number = _num(m)
            if number != real:
                found.append(f"{where} mentions a score of {number}")
    return found


# ---------------------------------------------------------------- nodes


def check_input_node(state: AgentState) -> AgentState:
    inp = state["input"]
    if not any(getattr(inp, c) is not None for c in COMPONENTS) and inp.ml_credit_score is None:
        return {"error": InsufficientData("No component produced an output to base a report on")}
    return {"attempts": 0, "warnings": [], "error": None}


def llm_report_node(state: AgentState) -> AgentState:
    attempts = state.get("attempts", 0) + 1
    try:
        res = llm.structured_call(system=SYSTEM_PROMPT, prompt=build_user_prompt(state["input"], state.get("reviewer_feedback", "")),
                                  output_model=CreditAssessmentReport)
    except LLMInvalidOutput as e:
        if attempts < MAX_LLM_ATTEMPTS:
            return {"attempts": attempts, "report": None, "reviewer_feedback": f"{e.message}. Return the complete report."}
        return {"attempts": attempts, "error": e}
    except AgentError as e:
        return {"attempts": attempts, "error": e}
    meta = dict(state.get("llm_meta") or {})
    meta.update(model=res.model, request_id=res.request_id)
    prev = meta.get("usage", {})
    meta["usage"] = {k: prev.get(k, 0) + res.usage.get(k, 0) for k in ("input_tokens", "output_tokens")}
    return {"attempts": attempts, "report": res.output, "llm_meta": meta, "reviewer_feedback": ""}


def find_issues(state: AgentState) -> List[str]:
    report, inp = state["report"], state["input"]
    issues = []
    allowed = _allowed(inp)
    if allowed and report.overall_recommendation not in allowed:
        why = ("the application has been routed for human review" if inp.routing.required
               else f"the credit risk assessment suggests '{inp.credit_risk['suggested_action']}'")
        issues.append(f"overall_recommendation is '{report.overall_recommendation}', but {why}; "
                      f"use one of {', '.join(sorted(allowed))}.")
    available = _available_sources(inp)
    for kind in ("strengths", "weaknesses", "risks"):
        for n, item in enumerate(getattr(report, kind), 1):
            bad = [s for s in item.sources if s not in available]
            if bad:
                issues.append(f"{kind} {n} ('{item.title}') cites {', '.join(bad)}, which produced no output.")
            if not item.sources:
                issues.append(f"{kind} {n} ('{item.title}') names no sources.")
    if not report.strengths and not report.weaknesses:
        issues.append("Neither strengths nor weaknesses were given.")
    missing = [c for c in COMPONENTS + ["ml_credit_score"] if c in inp.unavailable]
    if missing and not report.data_limitations:
        issues.append(f"{', '.join(missing)} unavailable but data_limitations is empty.")
    invented = _invented_scores(report, inp)
    if invented:
        issues.append("Only the model's credit score may be quoted, and it is attached separately: "
                      + "; ".join(invented) + ". Remove these numbers.")
    return issues


def _redact_scores(report: CreditAssessmentReport, inp: RecommendationInput) -> CreditAssessmentReport:
    real = round(inp.ml_credit_score.value) if inp.ml_credit_score else None

    def clean(value):
        if isinstance(value, str):
            return _SCORE_NEAR.sub(lambda m: m.group(0) if _num(m) == real
                                   else m.group(0).replace(str(_num(m)), "[score removed]"), value)
        if isinstance(value, dict):
            return {k: clean(v) for k, v in value.items()}
        if isinstance(value, list):
            return [clean(v) for v in value]
        return value
    return CreditAssessmentReport.model_validate(clean(report.model_dump()))


def review_node(state: AgentState) -> AgentState:
    issues = find_issues(state)
    if not issues:
        return {"reviewer_feedback": ""}
    if state["attempts"] < MAX_LLM_ATTEMPTS:
        return {"reviewer_feedback": "\n".join(f"- {i}" for i in issues)}

    report, inp = state["report"], state["input"]
    warnings = list(state.get("warnings", [])) + [f"Unresolved after review: {i}" for i in issues]
    available = _available_sources(inp)
    update: Dict[str, Any] = {k: [x.model_copy(update={"sources": [s for s in x.sources if s in available]})
                                  for x in getattr(report, k)] for k in ("strengths", "weaknesses", "risks")}
    allowed = _allowed(inp)
    if allowed and report.overall_recommendation not in allowed:
        update["overall_recommendation"] = "refer_for_human_review"
        warnings.append(f"Recommendation changed from '{report.overall_recommendation}' to 'refer_for_human_review' "
                        "because it contradicted the routing or the credit risk assessment.")
    report = report.model_copy(update=update)
    if _invented_scores(report, inp):
        report = _redact_scores(report, inp)
        warnings.append("Credit-score numbers not produced by the model were removed from the report.")
    return {"report": report, "reviewer_feedback": "", "warnings": warnings}


def finalize_node(state: AgentState) -> AgentState:
    inp = state["input"]
    score = inp.ml_credit_score
    return {"result": {
        "report": state["report"].model_dump(),
        # The only credit score in the report: the Random Forest model's prediction, as computed.
        "credit_score": ({"value": score.value, "scale": score.scale, "band": score.band, "source": "random_forest_model"}
                         if score else None),
        "key_figures": inp.key_figures,
        "routing": inp.routing.model_dump(),
        "components_used": sorted(_available_sources(inp) - {"routing"}),
        "unavailable": inp.unavailable,
        "warnings": state.get("warnings", []),
        "meta": {
            "agent": AGENT_NAME,
            "version": AGENT_VERSION,
            "source": "llm",
            "run_id": uuid.uuid4().hex,
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "llm_attempts": state["attempts"],
            **state.get("llm_meta", {}),
        },
    }}


def route_after_check(state: AgentState) -> str:
    return END if state.get("error") else "llm_report"


def route_after_llm(state: AgentState) -> str:
    if state.get("error"):
        return END
    return "llm_report" if state.get("report") is None else "review"


def route_after_review(state: AgentState) -> str:
    return "llm_report" if state.get("reviewer_feedback") else "finalize"


def build_graph():
    g = StateGraph(AgentState)
    g.add_node("check_input", check_input_node)
    g.add_node("llm_report", llm_report_node)
    g.add_node("review", review_node)
    g.add_node("finalize", finalize_node)
    g.add_edge(START, "check_input")
    g.add_conditional_edges("check_input", route_after_check, ["llm_report", END])
    g.add_conditional_edges("llm_report", route_after_llm, ["llm_report", "review", END])
    g.add_conditional_edges("review", route_after_review, ["llm_report", "finalize"])
    g.add_edge("finalize", END)
    return g.compile()


GRAPH = build_graph()


def run(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Validate the payload and run the agent. Raises pydantic.ValidationError
    for malformed input and AgentError when no report can be produced."""
    state = GRAPH.invoke({"input": RecommendationInput.model_validate(payload)})
    if state.get("error"):
        raise state["error"]
    return state["result"]
