"""Credit-assessment workflow: orchestrates the CredChain agents with LangGraph,
routing each application by what the agents find.

    START -> prepare --(no usable data)--> END
                |
                +--> financial_analysis --+
                +--> fraud_check ---------+--> triage
                +--> ml_score ------------+       |
                                                  +--(fraud found something)--> fraud_investigation -> post_investigation
                                                  |                                                          |
                                                  |       (high suspicion / concerns confirmed) --> human_review
                                                  +--(nothing found)--> credit_risk <--(benign / inconclusive)--+
                                                                             |
                                                                     uncertainty_check
                                                                       |            |
                                                        (any doubt) human_review   decision_ready (no doubts)
                                                                       |            |
                                                                       +--> recommendation <+
                                                                                  |
                                                                               report --> END

Decision nodes (triage, post_investigation, uncertainty_check) record where
the workflow goes and why in `decisions`; the conditional edges follow those
recorded decisions, so every route taken is explained in the report.

- Upstream steps run in parallel, reuse cached outputs unless refreshed, and
  record failures instead of stopping the workflow.
- fraud_investigation runs only when the fraud check found something.
- credit_risk is not run when the application is already going to human
  review because of fraud concerns: its answer would not change that.
- human_review builds a review case (priority, reasons, checklist, questions);
  decision_ready marks applications with no doubts for a normal decision.
  The admin decides either way.
- recommendation: the Recommendation Agent combines every output and the
  routing into the final credit assessment report. The credit score in it is
  the Random Forest prediction, attached by code; the LLM never writes one.
"""
import logging
import time
from typing import Any, Callable, Dict, List, Optional

from langgraph.graph import END, START, StateGraph
from pydantic import ValidationError

import scoring
from agents import credit_risk, financial_analysis, fraud_detection, fraud_investigation, recommendation
from agents.credit_risk.metrics import compute_metrics as compute_credit_metrics
from agents.credit_risk.metrics import check_sufficient as credit_check_sufficient
from agents.credit_risk.schemas import CreditRiskProfile
from agents.errors import AgentError

from .state import STEPS, Decision, StepResult, WorkflowInput, WorkflowState

log = logging.getLogger("credchain.workflows")

WORKFLOW_NAME = "credit-assessment"
WORKFLOW_VERSION = "3.0"
UPSTREAM_STEPS = ["financial_analysis", "fraud_check", "ml_score"]
# Errors meaning the LLM cannot be used at all: running another the LLM step would only fail the same way.
FATAL_LLM_CODES = {"llm_not_configured", "llm_auth_failed", "llm_request_rejected"}

# ---- routing policy -------------------------------------------------------
INVESTIGATE_SUSPICION = {"medium", "high"}   # ... or any single high-severity finding
ESCALATE_SUSPICION = {"high"}                # always goes to a human, after the investigation
REVIEW_ACTIONS = {"needs_review", "not_recommended"}
# Model score bands, as on the applicant's score page (750+ Excellent, 650+ Good, 500+ Fair).
MODEL_RISK_BANDS = [(750, "low"), (650, "moderate"), (500, "high"), (0, "very_high")]
RISK_ORDER = ["low", "moderate", "high", "very_high"]
MAX_MODEL_DISAGREEMENT = 1                   # risk levels apart before it counts as a conflict


def _error(e: Exception) -> Dict[str, Any]:
    if isinstance(e, AgentError):
        return {"code": e.code, "message": e.message, "retryable": e.retryable, "http_status": e.status}
    if isinstance(e, ValidationError):
        return {"code": "invalid_input", "message": "Invalid input for this step", "retryable": False, "http_status": 400}
    return {"code": "agent_error", "message": "Step failed unexpectedly", "retryable": False, "http_status": 500}


def _execute(step: str, fn: Callable[[], Dict[str, Any]], reusable: Any = None) -> WorkflowState:
    """Run one step, or reuse `reusable`, and record the outcome in shared state."""
    started = time.perf_counter()
    if reusable is not None:
        result: StepResult = {"status": "reused", "output": reusable, "error": None, "duration_ms": 0}
    else:
        try:
            result = {"status": "generated", "output": fn(), "error": None}
        except Exception as e:  # recorded, never raised: one failing agent must not sink the others
            if not isinstance(e, (AgentError, ValidationError)):
                log.exception("Workflow step %s failed", step)
            result = {"status": "failed", "output": None, "error": _error(e)}
        result["duration_ms"] = round((time.perf_counter() - started) * 1000)
    entry = {"step": step, "status": result["status"], "duration_ms": result["duration_ms"]}
    if result.get("error"):
        entry["error"] = result["error"]["code"]
    return {"results": {step: result}, "trace": [entry]}


def _skip(step: str, reason: str, error: Optional[Dict[str, Any]] = None) -> WorkflowState:
    result: StepResult = {"status": "skipped", "output": None, "error": error, "reason": reason, "duration_ms": 0}
    return {"results": {step: result}, "trace": [{"step": step, "status": "skipped", "duration_ms": 0}]}


def _decide(node: str, route: str, reasons: List[str]) -> WorkflowState:
    return {"decisions": [Decision(node=node, route=route, reasons=reasons)],
            "trace": [{"step": node, "status": "routed", "route": route}]}


def _last_route(state: WorkflowState, node: str) -> str:
    return next(d["route"] for d in reversed(state["decisions"]) if d["node"] == node)


def _cached(inp: WorkflowInput, step: str):
    return None if step in inp.refresh else inp.cached.get(step)


def _output(state: WorkflowState, step: str):
    r = state.get("results", {}).get(step)
    return r["output"] if r and r["status"] in ("generated", "reused") else None


def _version(out):
    # run_id is unique per agent run (generated_at only has one-second precision).
    return (out["meta"].get("run_id") or out["meta"].get("generated_at")) if out else None


def _fatal_error(state: WorkflowState) -> Optional[Dict[str, Any]]:
    return next((r["error"] for r in state.get("results", {}).values()
                 if r["status"] == "failed" and r["error"]["code"] in FATAL_LLM_CODES), None)


def _fraud_signals(state: WorkflowState):
    fraud = _output(state, "fraud_check")
    if not fraud:
        return None, []
    a = fraud["assessment"]
    return a.get("suspicion_level"), [f for f in a.get("findings", []) if f.get("severity") == "high"]


# ---------------------------------------------------------------- work nodes


def prepare_node(state: WorkflowState) -> WorkflowState:
    inp = state["input"]
    try:
        credit_check_sufficient(CreditRiskProfile(platform=inp.platform, submission=inp.submission))
    except AgentError as e:
        return {"error": e, "trace": [{"step": "prepare", "status": "failed", "error": e.code}]}
    return {"error": None, "trace": [{"step": "prepare", "status": "ok"}]}


def financial_analysis_node(state: WorkflowState) -> WorkflowState:
    inp = state["input"]
    s = inp.submission

    def run():
        return financial_analysis.run({
            "platform": inp.platform, "monthly_income": s.monthly_income,
            "employment_duration_years": s.employment_duration_years, "weekly_hours": s.weekly_hours,
            "platform_rating": s.platform_rating, "verification_status": s.verification_status,
            "dues": [d.model_dump(mode="json") for d in s.dues] if s.dues is not None else None,
        })
    return _execute("financial_analysis", run, _cached(inp, "financial_analysis"))


def fraud_check_node(state: WorkflowState) -> WorkflowState:
    inp = state["input"]
    return _execute("fraud_check", lambda: fraud_detection.run({
        "platform": inp.platform,
        "submission": inp.submission.model_dump(mode="json"),
        "history": [h.model_dump(mode="json") for h in inp.history],
    }), _cached(inp, "fraud_check"))


def ml_score_node(state: WorkflowState) -> WorkflowState:
    inp = state["input"]

    def run():
        try:
            return {"score": scoring.score_submission(inp.platform, inp.submission), "scale": "300-900"}
        except scoring.MissingModelInput as e:
            # Never score unknown values as 0: no score is better than a misleading one.
            raise AgentError(f"Model credit score unavailable: {e}") from e
        except Exception as e:
            log.warning("Model score unavailable: %s", e)
            raise AgentError("Model credit score unavailable") from e
    result = _execute("ml_score", run)
    if result["results"]["ml_score"]["status"] == "failed":
        result["results"]["ml_score"]["error"].update(code="model_score_unavailable", http_status=502)
        result["trace"][0]["error"] = "model_score_unavailable"
    return result


def fraud_investigation_node(state: WorkflowState) -> WorkflowState:
    inp = state["input"]
    fraud, financial = _output(state, "fraud_check"), _output(state, "financial_analysis")
    inputs = {"fraud_check": _version(fraud), "financial_analysis": _version(financial)}
    cached = _cached(inp, "fraud_investigation")
    if cached is not None and cached.get("inputs") == inputs:
        return _execute("fraud_investigation", lambda: None, cached)

    def run():
        output = fraud_investigation.run({
            "platform": inp.platform,
            "submission": inp.submission.model_dump(mode="json"),
            "history": [h.model_dump(mode="json") for h in inp.history],
            "fraud_assessment": fraud["assessment"],
            "automated_checks": fraud.get("automated_checks", []),
            "financial_analysis": financial["insights"] if financial else None,
        })
        output["inputs"] = inputs
        return output
    return _execute("fraud_investigation", run)


def credit_risk_node(state: WorkflowState) -> WorkflowState:
    inp = state["input"]
    results = state["results"]
    financial, fraud, ml = (_output(state, s) for s in UPSTREAM_STEPS)
    investigation = _output(state, "fraud_investigation")
    inputs = {
        "financial_analysis": _version(financial),
        "fraud_check": _version(fraud),
        "fraud_investigation": _version(investigation),
        "ml_credit_score": ml["score"] if ml else None,
    }
    unavailable = {s if s != "ml_score" else "ml_credit_score": results[s]["error"]["code"]
                   for s in UPSTREAM_STEPS if results[s]["status"] == "failed"}

    cached = _cached(inp, "credit_risk")
    if cached is not None and cached.get("inputs") == inputs:
        out = _execute("credit_risk", lambda: None, cached)
        out["results"]["credit_risk"]["complete"] = not unavailable
        return out

    fatal = _fatal_error(state)
    if fatal:
        out = _skip("credit_risk", f"the LLM is unavailable ({fatal['code']})",
                    {**fatal, "message": f"Skipped: the LLM is unavailable ({fatal['code']})"})
        out["results"]["credit_risk"]["complete"] = False
        return out

    def run():
        inv = investigation["investigation"] if investigation else None
        output = credit_risk.run({
            "platform": inp.platform,
            "submission": inp.submission.model_dump(mode="json"),
            "history": [h.model_dump(mode="json") for h in inp.history],
            "upstream": {
                "financial_analysis": financial["insights"] if financial else None,
                "fraud_check": fraud["assessment"] if fraud else None,
                "fraud_investigation": inv,
                "ml_credit_score": inputs["ml_credit_score"],
                "unavailable": unavailable,
            },
        })
        output["inputs"] = inputs
        return output
    out = _execute("credit_risk", run)
    out["results"]["credit_risk"]["complete"] = out["results"]["credit_risk"]["status"] == "generated" and not unavailable
    return out


# ---------------------------------------------------------------- decision nodes


def triage_node(state: WorkflowState) -> WorkflowState:
    """After the parallel steps: does the fraud check call for a closer look?"""
    suspicion, high_findings = _fraud_signals(state)
    fraud_result = state["results"]["fraud_check"]
    if fraud_result["status"] == "failed":
        return _decide("triage", "credit_risk", [f"Fraud check failed ({fraud_result['error']['code']}); "
                                                 "continuing without it."])
    reasons = []
    if suspicion in INVESTIGATE_SUSPICION:
        reasons.append(f"Fraud check found {suspicion} suspicion.")
    if high_findings:
        reasons.append(f"{len(high_findings)} high-severity fraud finding(s): " + "; ".join(f["title"] for f in high_findings))
    if reasons:
        fatal = _fatal_error(state)
        if fatal:  # the investigation would fail the same way; a human must look instead
            return _decide("triage", "human_review", reasons + [f"Investigation not possible: the LLM is unavailable ({fatal['code']})."])
        return _decide("triage", "fraud_investigation", reasons)
    found = "no" if suspicion in (None, "none") else suspicion
    return _decide("triage", "credit_risk", [f"Fraud check found {found} suspicion; no investigation needed."])


def post_investigation_node(state: WorkflowState) -> WorkflowState:
    suspicion, _ = _fraud_signals(state)
    inv_result = state["results"]["fraud_investigation"]
    inv = _output(state, "fraud_investigation")
    outcome = inv["investigation"]["outcome"] if inv else None
    if suspicion in ESCALATE_SUSPICION:
        reasons = [f"Fraud check found {suspicion} suspicion: always reviewed by a person."]
        if outcome:
            reasons.append(f"Investigation outcome: {outcome}.")
        return _decide("post_investigation", "human_review", reasons)
    if outcome == "concerns_confirmed":
        return _decide("post_investigation", "human_review", ["Investigation confirmed concerns in the records."])
    if inv is None:
        return _decide("post_investigation", "credit_risk",
                       [f"Investigation failed ({inv_result['error']['code']}); assessing credit risk, flagged for review."])
    return _decide("post_investigation", "credit_risk", [f"Investigation outcome: {outcome}."])


def _model_risk(score: float) -> str:
    return next(level for floor, level in MODEL_RISK_BANDS if score >= floor)


def uncertainty_check_node(state: WorkflowState) -> WorkflowState:
    """After credit risk: is the assessment certain enough to decide normally?"""
    results = state["results"]
    credit = _output(state, "credit_risk")
    financial = _output(state, "financial_analysis")
    investigation = _output(state, "fraud_investigation")
    ml = _output(state, "ml_score")
    reasons = []

    cr = results["credit_risk"]
    if credit is None:
        reasons.append(f"No credit risk assessment ({cr['status']}: {cr.get('reason') or cr['error']['code']}).")
    else:
        a = credit["assessment"]
        if a.get("confidence") == "low":
            reasons.append("Credit risk assessment has low confidence.")
        if a.get("suggested_action") in REVIEW_ACTIONS:
            reasons.append(f"Credit risk assessment suggests '{a['suggested_action']}'.")
        if credit.get("warnings"):
            reasons.append("Credit risk assessment has unresolved consistency warnings.")
        if not cr.get("complete"):
            missing = ", ".join(credit.get("inputs_used", {}).get("unavailable", {}) or ["some inputs"])
            reasons.append(f"Credit risk was assessed without: {missing}.")
        if ml and a.get("risk_level") in RISK_ORDER:
            model_level = _model_risk(ml["score"])
            gap = abs(RISK_ORDER.index(model_level) - RISK_ORDER.index(a["risk_level"]))
            if gap > MAX_MODEL_DISAGREEMENT:
                reasons.append(f"Model score {ml['score']:g} suggests {model_level} risk but the AI assessment says "
                               f"{a['risk_level']}.")
    if financial is None:
        reasons.append(f"Financial analysis unavailable ({results['financial_analysis']['error']['code']}).")
    elif financial["insights"].get("confidence") == "low":
        reasons.append("Financial analysis has low confidence.")
    if results["fraud_check"]["status"] == "failed":
        reasons.append(f"Fraud check unavailable ({results['fraud_check']['error']['code']}), so fraud was not ruled out.")
    inv_result = results.get("fraud_investigation")
    if inv_result and inv_result["status"] == "failed":
        reasons.append(f"Fraud investigation failed ({inv_result['error']['code']}), so flagged items were not cleared.")
    if investigation and investigation["investigation"]["outcome"] == "inconclusive":
        reasons.append("Fraud investigation was inconclusive: flagged items need verifying.")

    return _decide("uncertainty_check", "human_review" if reasons else "decision_ready",
                   reasons or ["All assessments are complete, consistent and confident."])


# ---------------------------------------------------------------- outcome nodes


def human_review_node(state: WorkflowState) -> WorkflowState:
    results = state["results"]
    updates: WorkflowState = {"results": {}, "trace": []}
    # Steps the routing did not need, recorded with the reason.
    if "fraud_investigation" not in results:
        u = _skip("fraud_investigation", "Not needed: nothing to investigate.")
        updates["results"].update(u["results"])
    if "credit_risk" not in results:
        u = _skip("credit_risk", "Not run: the application goes to human review because of fraud concerns.")
        updates["results"].update(u["results"])
        updates["trace"] += u["trace"]

    reasons = [r for d in state["decisions"] if d["route"] == "human_review" for r in d["reasons"]]
    suspicion, _ = _fraud_signals(state)
    inv = _output(state, "fraud_investigation")
    credit = _output(state, "credit_risk")
    outcome = inv["investigation"]["outcome"] if inv else None
    action = credit["assessment"].get("suggested_action") if credit else None
    priority = ("high" if suspicion == "high" or outcome == "concerns_confirmed" or action == "not_recommended"
                else "medium" if suspicion == "medium" or outcome == "inconclusive" or action == "needs_review"
                else "low")

    checklist: List[Dict[str, Any]] = []
    if inv:
        checklist += [{"source": "fraud_investigation", **c} for c in inv["investigation"]["verification_checklist"]]
    fraud = _output(state, "fraud_check")
    if fraud and not inv:
        checklist += [{"source": "fraud_check", "item": f["title"], "what_to_look_for": f["verification_step"]}
                      for f in fraud["assessment"].get("findings", []) if f.get("verification_step")]
    if credit:
        checklist += [{"source": "credit_risk", "item": c} for c in credit["assessment"].get("conditions", [])]

    updates["review"] = {
        "required": True,
        "status": "awaiting_human_review",
        "priority": priority,
        "reasons": reasons,
        "checklist": checklist,
        "questions_for_applicant": inv["investigation"]["questions_for_applicant"] if inv else [],
    }
    return updates


def decision_ready_node(state: WorkflowState) -> WorkflowState:
    credit = _output(state, "credit_risk")
    updates: WorkflowState = {"results": {}}
    if "fraud_investigation" not in state["results"]:
        updates["results"].update(_skip("fraud_investigation", "Not needed: nothing to investigate.")["results"])
    updates["review"] = {
        "required": False,
        "status": "ready_for_decision",
        "priority": "none",
        "reasons": [],
        "checklist": [{"source": "credit_risk", "item": c} for c in credit["assessment"].get("conditions", [])],
        "questions_for_applicant": [],
    }
    return updates


# Exact figures for the final report, computed from the applicant's data (not from any agent).
KEY_FIGURES = ["monthly_income", "total_monthly_dues", "disposable_income", "debt_to_income", "due_count",
               "late_payment_count", "max_days_late", "emi_headroom", "stressed_disposable_income",
               "income_variation", "income_change_since_first", "employment_duration_years", "weekly_hours",
               "platform_rating"]


def recommendation_node(state: WorkflowState) -> WorkflowState:
    inp = state["input"]
    results = state["results"]
    financial, fraud, ml, inv, credit = (_output(state, s) for s in STEPS[:5])
    review = state["review"]
    routing = {k: review[k] for k in ("required", "status", "priority", "reasons")}
    inputs = {"financial_analysis": _version(financial), "fraud_check": _version(fraud),
              "fraud_investigation": _version(inv), "credit_risk": _version(credit),
              "ml_credit_score": ml["score"] if ml else None, "routing": routing}

    cached = _cached(inp, "recommendation")
    if cached is not None and cached.get("inputs") == inputs:
        return _execute("recommendation", lambda: None, cached)
    fatal = _fatal_error(state)
    if fatal:
        return _skip("recommendation", f"the LLM is unavailable ({fatal['code']})",
                     {**fatal, "message": f"Skipped: the LLM is unavailable ({fatal['code']})"})

    metrics = compute_credit_metrics(CreditRiskProfile(platform=inp.platform, submission=inp.submission, history=inp.history))
    # Steps that failed or were not run, and why. A step that was simply not
    # needed (no investigation for a clean application) is not a data gap.
    unavailable = {s: (r["error"]["code"] if r.get("error") else r.get("reason", r["status"]))
                   for s, r in results.items()
                   if r["status"] in ("failed", "skipped") and s != "recommendation"
                   and not (r.get("reason") or "").startswith("Not needed")}

    def run():
        output = recommendation.run({
            "platform": inp.platform,
            "key_figures": {k: getattr(metrics, k) for k in KEY_FIGURES},
            "financial_analysis": financial["insights"] if financial else None,
            "fraud_check": fraud["assessment"] if fraud else None,
            "fraud_investigation": inv["investigation"] if inv else None,
            "credit_risk": credit["assessment"] if credit else None,
            "ml_credit_score": {"value": ml["score"], "scale": ml["scale"], "band": scoring.score_band(ml["score"])} if ml else None,
            "routing": routing,
            "unavailable": unavailable,
        })
        output["inputs"] = inputs
        return output
    out = _execute("recommendation", run)
    # Complete = no input failed. Steps skipped by design (routed to review, not needed) don't count.
    failed = any(r["status"] == "failed" or (r["status"] == "skipped" and r.get("error"))
                 for s, r in results.items() if s != "recommendation")
    out["results"]["recommendation"]["complete"] = out["results"]["recommendation"]["status"] == "generated" and not failed
    return out


def report_node(state: WorkflowState) -> WorkflowState:
    results = state["results"]
    financial, fraud, ml, inv, credit, rec = (_output(state, s) for s in STEPS)
    review = state["review"]
    report = {
        "workflow": WORKFLOW_NAME,
        "version": WORKFLOW_VERSION,
        "outcome": review["status"],
        "overview": {
            "credit_risk_level": credit["assessment"]["risk_level"] if credit else None,
            "suggested_action": credit["assessment"]["suggested_action"] if credit else None,
            "financial_risk_level": financial["insights"]["risk_level"] if financial else None,
            "fraud_suspicion_level": fraud["assessment"]["suspicion_level"] if fraud else None,
            "fraud_investigation_outcome": inv["investigation"]["outcome"] if inv else None,
            "model_credit_score": ml["score"] if ml else None,
            "model_credit_score_band": scoring.score_band(ml["score"]) if ml else None,
            "recommendation": rec["report"]["overall_recommendation"] if rec else None,
            "requires_human_review": review["required"],
            "review_priority": review["priority"],
            "review_reasons": review["reasons"],
        },
        "review": review,
        # The final credit assessment report (None if the Recommendation Agent could not run).
        "assessment_report": rec,
        "path": [{"node": d["node"], "route": d["route"], "reasons": d["reasons"]} for d in state["decisions"]],
        "complete": all(results[s]["status"] in ("generated", "reused") or
                        (results[s]["status"] == "skipped" and not results[s].get("error")) for s in STEPS)
                    and (credit is None or bool(results["credit_risk"].get("complete")))
                    and rec is not None,
        "step_status": {s: results[s]["status"] for s in STEPS},
        "trace": state.get("trace", []),
    }
    return {"report": report}


# ---------------------------------------------------------------- graph


def build_graph():
    g = StateGraph(WorkflowState)
    for name, fn in [("prepare", prepare_node), ("financial_analysis", financial_analysis_node),
                     ("fraud_check", fraud_check_node), ("ml_score", ml_score_node), ("triage", triage_node),
                     ("fraud_investigation", fraud_investigation_node), ("post_investigation", post_investigation_node),
                     ("credit_risk", credit_risk_node), ("uncertainty_check", uncertainty_check_node),
                     ("human_review", human_review_node), ("decision_ready", decision_ready_node), ("report", report_node)]:
        g.add_node(name, fn)

    g.add_edge(START, "prepare")
    g.add_conditional_edges("prepare", lambda s: END if s.get("error") else UPSTREAM_STEPS, UPSTREAM_STEPS + [END])
    g.add_edge(UPSTREAM_STEPS, "triage")  # waits for all three
    g.add_conditional_edges("triage", lambda s: _last_route(s, "triage"),
                            ["fraud_investigation", "credit_risk", "human_review"])
    g.add_edge("fraud_investigation", "post_investigation")
    g.add_conditional_edges("post_investigation", lambda s: _last_route(s, "post_investigation"),
                            ["human_review", "credit_risk"])
    g.add_edge("credit_risk", "uncertainty_check")
    g.add_conditional_edges("uncertainty_check", lambda s: _last_route(s, "uncertainty_check"),
                            ["human_review", "decision_ready"])
    g.add_node("recommendation", recommendation_node)
    g.add_edge("human_review", "recommendation")
    g.add_edge("decision_ready", "recommendation")
    g.add_edge("recommendation", "report")
    g.add_edge("report", END)
    return g.compile()


GRAPH = build_graph()


def run(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Run the workflow. Returns every step's result and the report.
    Raises pydantic.ValidationError for malformed input and InsufficientData
    when there is nothing to assess. Individual step failures do not raise:
    they are reported and routed (usually to human review)."""
    inp = WorkflowInput.model_validate(payload)
    state = GRAPH.invoke({"input": inp, "results": {}, "decisions": [], "trace": []})
    if state.get("error"):
        raise state["error"]
    return {"steps": state["results"], "report": state["report"]}
