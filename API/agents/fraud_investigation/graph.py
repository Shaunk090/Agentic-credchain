"""Fraud Investigation Agent - LangGraph workflow.

  check_input -> llm_investigation -> review -> finalize
                       ^    |            |
                       |    +--(error)--> END (raises)
                       +-- retry once with feedback

review: every fraud finding must be reviewed exactly once; evidence must be
real check ids or field paths; the outcome must match the verdicts (not
"likely_benign" while a high-severity concern is supported, not
"concerns_confirmed" when nothing is supported). If the outcome still
contradicts the verdicts after a retry it becomes "inconclusive", the safe
choice that sends the case to a human.
"""
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, TypedDict

from langgraph.graph import END, START, StateGraph

from .. import llm
from ..errors import AgentError, InsufficientData, LLMInvalidOutput
from ..fraud_detection.checks import resolve_path
from ..fraud_detection.schemas import FraudProfile
from .prompts import SYSTEM_PROMPT, build_user_prompt
from .schemas import InvestigationProfile, InvestigationReport

AGENT_NAME = "fraud-investigation"
AGENT_VERSION = "1.0"
MAX_LLM_ATTEMPTS = 2


class AgentState(TypedDict, total=False):
    profile: InvestigationProfile
    report: Optional[InvestigationReport]
    attempts: int
    reviewer_feedback: str
    error: Optional[AgentError]
    llm_meta: Dict[str, Any]
    warnings: List[str]
    result: Dict[str, Any]


def _valid_ref(profile: InvestigationProfile, ref: str) -> bool:
    if ref in {c.id for c in profile.automated_checks}:
        return True
    return resolve_path(FraudProfile(platform=profile.platform, submission=profile.submission, history=profile.history), ref)


def check_input_node(state: AgentState) -> AgentState:
    if not state["profile"].fraud_assessment.findings:
        return {"error": InsufficientData("The fraud check has no findings to investigate")}
    return {"attempts": 0, "warnings": [], "error": None}


def llm_investigation_node(state: AgentState) -> AgentState:
    attempts = state.get("attempts", 0) + 1
    try:
        res = llm.structured_call(system=SYSTEM_PROMPT, prompt=build_user_prompt(state["profile"], state.get("reviewer_feedback", "")),
                                  output_model=InvestigationReport)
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


def _outcome_conflict(state: AgentState) -> Optional[str]:
    report, findings = state["report"], state["profile"].fraud_assessment.findings
    verdicts = {r.finding_index: r.verdict for r in report.finding_reviews if 0 <= r.finding_index < len(findings)}
    serious_supported = [i for i, v in verdicts.items() if v == "supported" and findings[i].severity == "high"]
    if report.outcome == "likely_benign" and serious_supported:
        return f"Outcome is 'likely_benign' but high-severity finding(s) {serious_supported} are 'supported'."
    if report.outcome == "concerns_confirmed" and "supported" not in verdicts.values():
        return "Outcome is 'concerns_confirmed' but no finding is 'supported'."
    return None


def find_issues(state: AgentState) -> List[str]:
    report, profile = state["report"], state["profile"]
    n = len(profile.fraud_assessment.findings)
    issues = []
    seen = [r.finding_index for r in report.finding_reviews]
    bad_idx = sorted({i for i in seen if not 0 <= i < n})
    if bad_idx:
        issues.append(f"finding_reviews refer to finding indexes {bad_idx}, but valid indexes are 0 to {n - 1}.")
    missing = [i for i in range(n) if i not in seen]
    if missing:
        issues.append(f"Findings {missing} were not reviewed; review every finding exactly once.")
    dupes = sorted({i for i in seen if seen.count(i) > 1})
    if dupes:
        issues.append(f"Findings {dupes} were reviewed more than once.")
    for r in report.finding_reviews:
        bad = [e for e in r.evidence if not _valid_ref(profile, e)]
        if bad:
            issues.append(f"Review of finding {r.finding_index} cites {', '.join(bad)}, which are not check ids or valid field paths.")
    conflict = _outcome_conflict(state)
    if conflict:
        issues.append(conflict)
    if not report.verification_checklist:
        issues.append("The verification checklist is empty.")
    return issues


def review_node(state: AgentState) -> AgentState:
    issues = find_issues(state)
    if not issues:
        return {"reviewer_feedback": ""}
    if state["attempts"] < MAX_LLM_ATTEMPTS:
        return {"reviewer_feedback": "\n".join(f"- {i}" for i in issues)}
    report, profile = state["report"], state["profile"]
    n = len(profile.fraud_assessment.findings)
    reviews = [r.model_copy(update={"evidence": [e for e in r.evidence if _valid_ref(profile, e)]})
               for r in report.finding_reviews if 0 <= r.finding_index < n]
    update: Dict[str, Any] = {"finding_reviews": reviews}
    warnings = list(state.get("warnings", [])) + [f"Unresolved after review: {i}" for i in issues]
    if _outcome_conflict(state):
        update["outcome"] = "inconclusive"
        warnings.append(f"Outcome changed from '{report.outcome}' to 'inconclusive' because it contradicted the finding reviews.")
    return {"report": report.model_copy(update=update), "reviewer_feedback": "", "warnings": warnings}


def finalize_node(state: AgentState) -> AgentState:
    return {"result": {
        "investigation": state["report"].model_dump(),
        "findings_investigated": len(state["profile"].fraud_assessment.findings),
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
    return END if state.get("error") else "llm_investigation"


def route_after_llm(state: AgentState) -> str:
    if state.get("error"):
        return END
    return "llm_investigation" if state.get("report") is None else "review"


def route_after_review(state: AgentState) -> str:
    return "llm_investigation" if state.get("reviewer_feedback") else "finalize"


def build_graph():
    g = StateGraph(AgentState)
    g.add_node("check_input", check_input_node)
    g.add_node("llm_investigation", llm_investigation_node)
    g.add_node("review", review_node)
    g.add_node("finalize", finalize_node)
    g.add_edge(START, "check_input")
    g.add_conditional_edges("check_input", route_after_check, ["llm_investigation", END])
    g.add_conditional_edges("llm_investigation", route_after_llm, ["llm_investigation", "review", END])
    g.add_conditional_edges("review", route_after_review, ["llm_investigation", "finalize"])
    g.add_edge("finalize", END)
    return g.compile()


GRAPH = build_graph()


def run(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Validate the payload and run the agent. Raises pydantic.ValidationError
    for malformed input and AgentError when no report can be produced."""
    state = GRAPH.invoke({"profile": InvestigationProfile.model_validate(payload)})
    if state.get("error"):
        raise state["error"]
    return state["result"]
