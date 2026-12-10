"""Fraud Detection Agent - LangGraph workflow.

  check_input -> run_checks -> llm_review -> verify_report -> finalize
                                  ^    |           |
                                  |    +--(error)--> END (raises)
                                  +-- retry once with feedback

- check_input: refuses empty submissions (no LLM call).
- run_checks: automated consistency checks report facts (flags).
- llm_review: the LLM weighs every flag, looks for other suspicious patterns
  and returns structured findings with explanations.
- verify_report: every evidence reference must point to a real check or a
  real field, every flag must be either used or cleared, and the suspicion
  level must match the findings. Problems go back to the LLM once.
"""
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, TypedDict

from langgraph.graph import END, START, StateGraph

from .. import llm
from ..errors import AgentError, LLMInvalidOutput
from .checks import check_sufficient, known_limitations, resolve_path, run_checks
from .prompts import SYSTEM_PROMPT, build_user_prompt
from .schemas import Flag, FraudAssessment, FraudProfile

AGENT_NAME = "fraud-detection"
AGENT_VERSION = "1.0"
MAX_LLM_ATTEMPTS = 2


class AgentState(TypedDict, total=False):
    profile: FraudProfile
    flags: List[Flag]
    limitations: List[str]
    report: Optional[FraudAssessment]
    attempts: int
    reviewer_feedback: str
    error: Optional[AgentError]
    llm_meta: Dict[str, Any]
    warnings: List[str]
    result: Dict[str, Any]


def _valid_ref(state: AgentState, ref: str) -> bool:
    return ref in {f.id for f in state["flags"]} or resolve_path(state["profile"], ref)


# ---------------------------------------------------------------- nodes


def check_input_node(state: AgentState) -> AgentState:
    try:
        check_sufficient(state["profile"])
    except AgentError as e:
        return {"error": e}
    return {"attempts": 0, "warnings": [], "error": None}


def run_checks_node(state: AgentState) -> AgentState:
    return {"flags": run_checks(state["profile"]), "limitations": known_limitations(state["profile"])}


def llm_review_node(state: AgentState) -> AgentState:
    attempts = state.get("attempts", 0) + 1
    prompt = build_user_prompt(state["profile"], state["flags"], state["limitations"], state.get("reviewer_feedback", ""))
    try:
        res = llm.structured_call(system=SYSTEM_PROMPT, prompt=prompt, output_model=FraudAssessment)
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


def find_report_issues(state: AgentState) -> List[str]:
    report = state["report"]
    flag_ids = {f.id for f in state["flags"]}
    issues = []
    used = set()
    for n, f in enumerate(report.findings, 1):
        if not f.evidence:
            issues.append(f"Finding {n} ('{f.title}') has no evidence.")
        bad = [r for r in f.evidence if not _valid_ref(state, r)]
        if bad:
            issues.append(f"Finding {n} ('{f.title}') cites {', '.join(bad)}, which are not check ids or valid field paths.")
        used.update(r for r in f.evidence if r in flag_ids)
    cleared = {c.check_id for c in report.cleared_checks}
    unknown = cleared - flag_ids
    if unknown:
        issues.append(f"cleared_checks lists {', '.join(sorted(unknown))}, which are not automated check ids.")
    unaddressed = flag_ids - used - cleared
    if unaddressed:
        issues.append(f"These automated checks were neither used as evidence nor cleared: {', '.join(sorted(unaddressed))}.")
    severities = {f.severity for f in report.findings}
    if report.suspicion_level == "none" and severities & {"medium", "high"}:
        issues.append("Suspicion level is 'none' but there are medium or high severity findings.")
    if report.suspicion_level in ("medium", "high") and not report.findings:
        issues.append(f"Suspicion level is '{report.suspicion_level}' but no findings support it.")
    return issues


def verify_report_node(state: AgentState) -> AgentState:
    issues = find_report_issues(state)
    if not issues:
        return {"reviewer_feedback": ""}
    if state["attempts"] < MAX_LLM_ATTEMPTS:
        return {"reviewer_feedback": "\n".join(f"- {i}" for i in issues)}

    # Still inconsistent after a retry: keep the report, drop references that
    # don't exist, and tell the admin what could not be resolved.
    report = state["report"]
    flag_ids = {f.id for f in state["flags"]}
    findings = [f.model_copy(update={"evidence": [r for r in f.evidence if _valid_ref(state, r)]}) for f in report.findings]
    cleared = [c for c in report.cleared_checks if c.check_id in flag_ids]
    warnings = list(state.get("warnings", [])) + [f"Unresolved after review: {i}" for i in issues]
    return {"report": report.model_copy(update={"findings": findings, "cleared_checks": cleared}),
            "reviewer_feedback": "", "warnings": warnings}


def finalize_node(state: AgentState) -> AgentState:
    return {"result": {
        "assessment": state["report"].model_dump(),
        "automated_checks": [f.model_dump() for f in state["flags"]],
        "limitations": state["limitations"],
        "warnings": state.get("warnings", []),
        "meta": {
            "agent": AGENT_NAME,
            "version": AGENT_VERSION,
            "source": "llm",
            "run_id": uuid.uuid4().hex,  # unique per run: identifies the exact version used downstream
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "llm_attempts": state["attempts"],
            "history_compared": len(state["profile"].history),
            **state.get("llm_meta", {}),
        },
    }}


# ---------------------------------------------------------------- routing


def route_after_check(state: AgentState) -> str:
    return END if state.get("error") else "run_checks"


def route_after_llm(state: AgentState) -> str:
    if state.get("error"):
        return END
    return "llm_review" if state.get("report") is None else "verify_report"


def route_after_verify(state: AgentState) -> str:
    return "llm_review" if state.get("reviewer_feedback") else "finalize"


def build_graph():
    g = StateGraph(AgentState)
    g.add_node("check_input", check_input_node)
    g.add_node("run_checks", run_checks_node)
    g.add_node("llm_review", llm_review_node)
    g.add_node("verify_report", verify_report_node)
    g.add_node("finalize", finalize_node)

    g.add_edge(START, "check_input")
    g.add_conditional_edges("check_input", route_after_check, ["run_checks", END])
    g.add_edge("run_checks", "llm_review")
    g.add_conditional_edges("llm_review", route_after_llm, ["llm_review", "verify_report", END])
    g.add_conditional_edges("verify_report", route_after_verify, ["llm_review", "finalize"])
    g.add_edge("finalize", END)
    return g.compile()


GRAPH = build_graph()


def run(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Validate the payload and run the agent.
    Raises pydantic.ValidationError for malformed input and AgentError
    (InsufficientData or an LLM error) when no report can be produced."""
    profile = FraudProfile.model_validate(payload)
    state = GRAPH.invoke({"profile": profile})
    if state.get("error"):
        raise state["error"]
    return state["result"]
