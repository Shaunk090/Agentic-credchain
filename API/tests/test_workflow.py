"""Tests for the credit-assessment workflow: LangGraph orchestration and
conditional routing of the agents. The agents are replaced with stubs, so
these run offline.

Run from the API folder:  python -m unittest discover -s tests -v
"""
import copy
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import scoring  # noqa: E402
from agents import credit_risk, errors, financial_analysis, fraud_detection, fraud_investigation, recommendation  # noqa: E402
from agents.fraud_detection.schemas import Submission  # noqa: E402
from workflows.credit_assessment import run  # noqa: E402

APPLICANT = {
    "platform": "Swiggy",
    "submission": {"submitted_at": "2026-12-01", "verification_status": "pending", "monthly_income": 25000,
                   "employment_duration_years": 3, "weekly_hours": 40, "platform_rating": 4,
                   "dues": [{"title": "Rent", "amount": 6000, "is_late": True, "days_late": 5, "due_date": "2026-11-01"},
                            {"title": "Phone", "amount": 1500, "is_late": False, "days_late": 0, "due_date": "2026-11-05"},
                            {"title": "Loan", "amount": 2500, "is_late": False, "days_late": 0, "due_date": "2026-11-10"},
                            {"title": "Power", "amount": 0, "is_late": False, "days_late": 0, "due_date": "2026-11-12"}]},
    "history": [{"submitted_at": "2026-09-01", "monthly_income": 24000, "verification_status": "rejected"}],
}
MODEL_SCORE = 612.4  # "high" risk band (500-649): agrees within one level with "moderate"/"very_high"


def meta(run_id):
    return {"generated_at": "2026-12-09T10:00:00+00:00", "run_id": run_id}


def fin_out(run_id="f1", confidence="high"):
    return {"insights": {"risk_level": "moderate", "summary": "fin", "confidence": confidence}, "meta": meta(run_id)}


def fraud_out(level="none", findings=(), run_id="x1"):
    return {"assessment": {"suspicion_level": level, "summary": "fraud",
                           "findings": [{"title": t, "severity": sev, "verification_step": f"check {t}"} for t, sev in findings]},
            "automated_checks": [{"id": "late_before_due:dues[0]", "category": "inconsistency", "detail": "d", "fields": []}],
            "meta": meta(run_id)}


def inv_out(outcome="likely_benign", run_id="i1"):
    return {"investigation": {"outcome": outcome, "summary": "inv", "outcome_explanation": "because",
                              "verification_checklist": [{"item": "Loan due date", "document": "dueCertificates", "what_to_look_for": "date"}],
                              "questions_for_applicant": ["When was the loan due?"]},
            "meta": meta(run_id)}


def credit_out(action="proceed_with_conditions", risk="moderate", confidence="high", warnings=()):
    return {"assessment": {"risk_level": risk, "suggested_action": action, "confidence": confidence,
                           "conditions": ["Verify bank statement"]},
            "inputs_used": {"unavailable": {}}, "warnings": list(warnings), "meta": meta("c1")}


def rec_out(recommendation="approve_with_conditions"):
    return {"report": {"overall_recommendation": recommendation, "executive_summary": "summary"},
            "credit_score": None, "meta": meta("r1")}


SUSPICIOUS = [("Late before due", "high"), ("Income tripled", "medium")]


class Recorder:
    """Stands in for an agent's run(): records calls, returns or raises."""
    def __init__(self, result, delay=0.0):
        self.result, self.delay, self.calls, self.threads = result, delay, [], []

    def __call__(self, payload):
        self.calls.append(payload)
        self.threads.append(threading.get_ident())
        time.sleep(self.delay)
        if isinstance(self.result, Exception):
            raise self.result
        return copy.deepcopy(self.result)


class WorkflowTestCase(unittest.TestCase):
    def setUp(self):
        self.fin, self.fraud = Recorder(fin_out()), Recorder(fraud_out())
        self.inv, self.credit, self.rec = Recorder(inv_out()), Recorder(credit_out()), Recorder(rec_out())
        self.score = mock.Mock(return_value=MODEL_SCORE)
        for target, attr, value in [(financial_analysis, "run", self.fin), (fraud_detection, "run", self.fraud),
                                    (fraud_investigation, "run", self.inv), (credit_risk, "run", self.credit),
                                    (recommendation, "run", self.rec),
                                    (scoring, "score_submission", self.score)]:
            p = mock.patch.object(target, attr, value)
            p.start()
            self.addCleanup(p.stop)

    def go(self, **extra):
        return run({**copy.deepcopy(APPLICANT), **extra})

    def routes(self, r):
        return [(d["node"], d["route"]) for d in r["report"]["path"]]


class RoutingTests(WorkflowTestCase):
    def test_clean_application_is_ready_for_decision(self):
        r = self.go()
        self.assertEqual(self.routes(r), [("triage", "credit_risk"), ("uncertainty_check", "decision_ready")])
        self.assertEqual(self.inv.calls, [])
        self.assertEqual(r["steps"]["fraud_investigation"]["status"], "skipped")
        self.assertEqual(r["steps"]["fraud_investigation"]["reason"], "Not needed: nothing to investigate.")
        self.assertEqual(r["report"]["outcome"], "ready_for_decision")
        self.assertFalse(r["report"]["overview"]["requires_human_review"])
        self.assertEqual(r["report"]["review"]["checklist"], [{"source": "credit_risk", "item": "Verify bank statement"}])
        self.assertTrue(r["report"]["complete"])

    def test_medium_suspicion_triggers_investigation_then_credit(self):
        self.fraud.result = fraud_out("medium", SUSPICIOUS)
        r = self.go()
        self.assertEqual(self.routes(r), [("triage", "fraud_investigation"), ("post_investigation", "credit_risk"),
                                          ("uncertainty_check", "decision_ready")])
        sent = self.inv.calls[0]
        self.assertEqual(sent["fraud_assessment"]["suspicion_level"], "medium")
        self.assertEqual(sent["automated_checks"][0]["id"], "late_before_due:dues[0]")
        self.assertEqual(sent["financial_analysis"]["risk_level"], "moderate")
        self.assertEqual(self.credit.calls[0]["upstream"]["fraud_investigation"]["outcome"], "likely_benign")
        self.assertEqual(r["report"]["overview"]["fraud_investigation_outcome"], "likely_benign")

    def test_high_severity_finding_alone_triggers_investigation(self):
        self.fraud.result = fraud_out("low", [("Late before due", "high")])
        r = self.go()
        self.assertEqual(r["report"]["path"][0]["route"], "fraud_investigation")
        self.assertIn("1 high-severity fraud finding(s): Late before due", r["report"]["path"][0]["reasons"])

    def test_low_suspicion_without_serious_findings_skips_investigation(self):
        self.fraud.result = fraud_out("low", [("Round numbers", "low")])
        self.assertEqual(self.routes(self.go())[0], ("triage", "credit_risk"))

    def test_confirmed_concerns_go_to_human_review_without_credit(self):
        self.fraud.result = fraud_out("medium", SUSPICIOUS)
        self.inv.result = inv_out("concerns_confirmed")
        r = self.go()
        self.assertEqual(self.routes(r), [("triage", "fraud_investigation"), ("post_investigation", "human_review")])
        self.assertEqual(self.credit.calls, [])
        self.assertEqual(r["steps"]["credit_risk"]["status"], "skipped")
        self.assertIn("human review because of fraud concerns", r["steps"]["credit_risk"]["reason"])
        review = r["report"]["review"]
        self.assertEqual((review["status"], review["priority"]), ("awaiting_human_review", "high"))
        self.assertIn("Investigation confirmed concerns in the records.", review["reasons"])
        self.assertEqual(review["checklist"][0]["document"], "dueCertificates")
        self.assertEqual(review["questions_for_applicant"], ["When was the loan due?"])

    def test_high_suspicion_always_goes_to_a_person(self):
        self.fraud.result = fraud_out("high", SUSPICIOUS)
        self.inv.result = inv_out("likely_benign")  # even a benign investigation doesn't clear high suspicion
        r = self.go()
        self.assertEqual(self.routes(r), [("triage", "fraud_investigation"), ("post_investigation", "human_review")])
        self.assertEqual(len(self.inv.calls), 1)  # still investigated, to prepare the reviewer
        self.assertEqual(self.credit.calls, [])
        self.assertEqual(r["report"]["review"]["priority"], "high")

    def test_inconclusive_investigation_is_assessed_then_reviewed(self):
        self.fraud.result = fraud_out("medium", SUSPICIOUS)
        self.inv.result = inv_out("inconclusive")
        r = self.go()
        self.assertEqual(self.routes(r)[-1], ("uncertainty_check", "human_review"))
        self.assertEqual(len(self.credit.calls), 1)
        review = r["report"]["review"]
        self.assertEqual(review["priority"], "medium")
        self.assertIn("Fraud investigation was inconclusive: flagged items need verifying.", review["reasons"])
        self.assertEqual([c["source"] for c in review["checklist"]], ["fraud_investigation", "credit_risk"])

    def test_without_investigation_checklist_uses_fraud_findings(self):
        self.fraud.result = fraud_out("low", [("Odd amounts", "medium")])
        self.credit.result = credit_out(action="needs_review")
        review = self.go()["report"]["review"]
        self.assertEqual(review["checklist"][0], {"source": "fraud_check", "item": "Odd amounts", "what_to_look_for": "check Odd amounts"})


class UncertaintyTests(WorkflowTestCase):
    def reasons(self, **extra):
        r = self.go(**extra)
        self.assertEqual(self.routes(r)[-1], ("uncertainty_check", "human_review"), r["report"]["path"])
        return " ".join(r["report"]["review"]["reasons"])

    def test_low_confidence_credit(self):
        self.credit.result = credit_out(confidence="low")
        self.assertIn("low confidence", self.reasons())

    def test_review_action(self):
        self.credit.result = credit_out(action="not_recommended")
        self.assertIn("'not_recommended'", self.reasons())
        self.assertEqual(self.go()["report"]["review"]["priority"], "high")

    def test_unresolved_warnings(self):
        self.credit.result = credit_out(warnings=["Unresolved after review: x"])
        self.assertIn("unresolved consistency warnings", self.reasons())

    def test_low_confidence_financial_analysis(self):
        self.fin.result = fin_out(confidence="low")
        self.assertIn("Financial analysis has low confidence", self.reasons())

    def test_missing_inputs(self):
        self.score.side_effect = RuntimeError("model missing")
        self.assertIn("assessed without", self.reasons())

    def test_model_and_ai_disagree(self):
        self.score.return_value = 800  # "low" risk band
        self.credit.result = credit_out(risk="very_high", action="proceed_with_conditions")
        self.assertIn("Model score 800 suggests low risk but the AI assessment says very_high", self.reasons())

    def test_small_disagreement_is_tolerated(self):
        self.credit.result = credit_out(risk="very_high")  # model band "high": one level apart
        self.assertEqual(self.go()["report"]["outcome"], "ready_for_decision")

    def test_fraud_check_failure(self):
        self.fraud.result = errors.LLMRateLimited("slow")
        r = self.go()
        self.assertEqual(self.routes(r)[0], ("triage", "credit_risk"))
        self.assertEqual(self.credit.calls[0]["upstream"]["unavailable"], {"fraud_check": "llm_rate_limited"})
        self.assertIn("so fraud was not ruled out", " ".join(r["report"]["review"]["reasons"]))

    def test_investigation_failure(self):
        self.fraud.result = fraud_out("medium", SUSPICIOUS)
        self.inv.result = errors.LLMUnavailable("down")
        r = self.go()
        self.assertEqual(self.routes(r)[1], ("post_investigation", "credit_risk"))
        self.assertIsNone(self.credit.calls[0]["upstream"]["fraud_investigation"])
        self.assertIn("flagged items were not cleared", " ".join(r["report"]["review"]["reasons"]))

    def test_claude_unusable(self):
        self.fin.result = self.fraud.result = errors.LLMNotConfigured("no key")
        r = self.go()
        self.assertEqual(self.credit.calls, [])
        self.assertEqual(r["steps"]["credit_risk"]["error"]["code"], "llm_not_configured")
        self.assertEqual(r["report"]["outcome"], "awaiting_human_review")
        self.assertFalse(r["report"]["complete"])

    def test_claude_unusable_with_suspicion_goes_straight_to_review(self):
        self.fin.result = errors.LLMNotConfigured("no key")
        r = self.go(cached={"fraud_check": fraud_out("medium", SUSPICIOUS)})
        self.assertEqual(self.routes(r), [("triage", "human_review")])
        self.assertEqual((self.inv.calls, self.credit.calls), ([], []))
        self.assertIn("Investigation not possible", " ".join(r["report"]["review"]["reasons"]))


class SequencingAndCachingTests(WorkflowTestCase):
    def test_parallel_upstream_and_trace(self):
        self.fin.delay = self.fraud.delay = 0.6
        started = time.perf_counter()
        r = self.go()
        self.assertLess(time.perf_counter() - started, 1.0)
        self.assertNotEqual(self.fin.threads[0], self.fraud.threads[0])
        steps = [t["step"] for t in r["report"]["trace"]]
        self.assertEqual(steps[0], "prepare")
        self.assertEqual(set(steps[1:4]), {"financial_analysis", "fraud_check", "ml_score"})
        self.assertEqual(steps[4:], ["triage", "credit_risk", "uncertainty_check", "recommendation"])

    def test_credit_receives_outputs_and_records_versions(self):
        r = self.go()
        up = self.credit.calls[0]["upstream"]
        self.assertEqual((up["fraud_check"]["suspicion_level"], up["ml_credit_score"], up["unavailable"]), ("none", MODEL_SCORE, {}))
        self.assertEqual(r["steps"]["credit_risk"]["output"]["inputs"],
                         {"financial_analysis": "f1", "fraud_check": "x1", "fraud_investigation": None, "ml_credit_score": MODEL_SCORE})

    def test_everything_reused_from_cache(self):
        fraud = fraud_out("medium", SUSPICIOUS, run_id="x0")
        inv = {**inv_out(run_id="i0"), "inputs": {"fraud_check": "x0", "financial_analysis": "f0"}}
        credit = {**credit_out(), "inputs": {"financial_analysis": "f0", "fraud_check": "x0", "fraud_investigation": "i0",
                                             "ml_credit_score": MODEL_SCORE}}
        routing = {"required": True, "status": "awaiting_human_review", "priority": "medium",
                   "reasons": ["Fraud investigation was inconclusive: flagged items need verifying."]}
        self.inv.result = inv_out("inconclusive")
        inv["investigation"]["outcome"] = "inconclusive"
        rec = {**rec_out("refer_for_human_review"), "inputs": {"financial_analysis": "f0", "fraud_check": "x0", "fraud_investigation": "i0",
                                                               "credit_risk": "c1", "ml_credit_score": MODEL_SCORE, "routing": routing}}
        r = self.go(cached={"financial_analysis": fin_out("f0"), "fraud_check": fraud, "fraud_investigation": inv,
                            "credit_risk": credit, "recommendation": rec})
        self.assertEqual((self.fin.calls, self.fraud.calls, self.inv.calls, self.credit.calls, self.rec.calls), ([], [], [], [], []))
        self.assertEqual(r["report"]["step_status"], {"financial_analysis": "reused", "fraud_check": "reused", "ml_score": "generated",
                                                      "fraud_investigation": "reused", "credit_risk": "reused", "recommendation": "reused"})

    def test_refreshed_fraud_check_redoes_investigation_and_credit(self):
        self.fraud.result = fraud_out("medium", SUSPICIOUS, run_id="x-new")
        inv = {**inv_out(run_id="i0"), "inputs": {"fraud_check": "x0", "financial_analysis": "f0"}}
        credit = {**credit_out(), "inputs": {"financial_analysis": "f0", "fraud_check": "x0", "fraud_investigation": "i0",
                                             "ml_credit_score": MODEL_SCORE}}
        self.go(cached={"financial_analysis": fin_out("f0"), "fraud_check": fraud_out("medium", SUSPICIOUS, run_id="x0"),
                        "fraud_investigation": inv, "credit_risk": credit}, refresh=["fraud_check"])
        self.assertEqual((len(self.inv.calls), len(self.credit.calls)), (1, 1))

    def test_nothing_to_assess(self):
        with self.assertRaises(errors.InsufficientData):
            run({"platform": "Uber", "submission": {"weekly_hours": 40}})
        self.assertEqual((self.fin.calls, self.fraud.calls), ([], []))

    def test_invalid_input(self):
        from pydantic import ValidationError
        with self.assertRaises(ValidationError):
            run({"platform": "Uber"})
        with self.assertRaises(ValidationError):
            self.go(refresh=["not_a_step"])

    def test_unexpected_exception_is_contained(self):
        self.fin.result = KeyError("bug")
        with self.assertLogs("credchain.workflows", "ERROR"):
            r = self.go()
        self.assertEqual(r["steps"]["financial_analysis"]["error"]["code"], "agent_error")
        self.assertEqual(r["report"]["step_status"]["credit_risk"], "generated")


class RecommendationStepTests(WorkflowTestCase):
    def test_receives_every_output_routing_and_exact_figures(self):
        r = self.go()
        sent = self.rec.calls[0]
        self.assertEqual(sent["financial_analysis"]["risk_level"], "moderate")
        self.assertEqual(sent["fraud_check"]["suspicion_level"], "none")
        self.assertIsNone(sent["fraud_investigation"])
        self.assertEqual(sent["credit_risk"]["suggested_action"], "proceed_with_conditions")
        self.assertEqual(sent["routing"]["status"], "ready_for_decision")
        self.assertEqual(sent["ml_credit_score"], {"value": MODEL_SCORE, "scale": "300-900", "band": "Fair"})
        figures = sent["key_figures"]
        self.assertEqual((figures["monthly_income"], figures["total_monthly_dues"], figures["emi_headroom"]), (25000, 10000, 2500))
        self.assertEqual(sent["unavailable"], {})  # an investigation that wasn't needed is not a data gap
        self.assertEqual(r["report"]["assessment_report"]["report"]["overall_recommendation"], "approve_with_conditions")
        self.assertEqual(r["report"]["overview"]["recommendation"], "approve_with_conditions")
        self.assertEqual(r["report"]["overview"]["model_credit_score_band"], "Fair")
        self.assertTrue(r["report"]["complete"])

    def test_runs_on_human_review_path_without_credit(self):
        self.fraud.result = fraud_out("high", SUSPICIOUS)
        r = self.go()
        sent = self.rec.calls[0]
        self.assertIsNone(sent["credit_risk"])
        self.assertIn("human review because of fraud concerns", sent["unavailable"]["credit_risk"])
        self.assertTrue(sent["routing"]["required"])
        self.assertEqual(sent["fraud_investigation"]["outcome"], "likely_benign")
        self.assertEqual(self.routes(r)[-1], ("post_investigation", "human_review"))

    def test_complete_only_when_no_input_failed(self):
        self.assertTrue(self.go()["steps"]["recommendation"]["complete"])
        self.fraud.result = fraud_out("high", SUSPICIOUS)  # credit skipped by routing: still complete
        self.assertTrue(self.go()["steps"]["recommendation"]["complete"])
        self.fraud.result = errors.LLMRateLimited("slow")  # an input failed: not complete, so not cached
        self.assertFalse(self.go()["steps"]["recommendation"]["complete"])

    def test_recomputed_when_routing_changes(self):
        stale = {**rec_out(), "inputs": {"financial_analysis": "f1", "fraud_check": "x1", "fraud_investigation": None, "credit_risk": "c1",
                                         "ml_credit_score": MODEL_SCORE, "routing": {"required": True, "status": "awaiting_human_review",
                                                                                     "priority": "low", "reasons": ["old"]}}}
        self.go(cached={"recommendation": stale})
        self.assertEqual(len(self.rec.calls), 1)

    def test_failure_is_recorded(self):
        self.rec.result = errors.LLMRateLimited("slow")
        r = self.go()
        self.assertEqual(r["steps"]["recommendation"]["error"]["code"], "llm_rate_limited")
        self.assertIsNone(r["report"]["assessment_report"])
        self.assertFalse(r["report"]["complete"])
        self.assertEqual(r["report"]["overview"]["credit_risk_level"], "moderate")  # the rest of the report survives

    def test_skipped_when_claude_unusable(self):
        self.fin.result = self.fraud.result = errors.LLMNotConfigured("no key")
        r = self.go()
        self.assertEqual(self.rec.calls, [])
        self.assertEqual(r["steps"]["recommendation"]["status"], "skipped")
        self.assertEqual(r["report"]["overview"]["model_credit_score"], MODEL_SCORE)  # the model still scores


class ScoringTests(unittest.TestCase):
    def test_score_bands_match_score_page(self):
        self.assertEqual([scoring.score_band(s) for s in (820, 750, 749.6, 650, 612.4, 500, 499)],
                         ["Excellent", "Excellent", "Excellent", "Good", "Fair", "Fair", "Needs Improvement"])

    def test_features_match_backend_mapping(self):
        s = Submission.model_validate(APPLICANT["submission"])
        self.assertEqual(scoring.features_from_submission("uber", s), {
            "platform": "uber", "income": 25000, "dues": 10000, "default_rate": 0.25,
            "cost_to_income": 0.4, "platform_rating": 8, "work_hours_per_week": 40})

    def test_model_refuses_to_score_missing_values(self):
        for field in ("monthly_income", "weekly_hours", "platform_rating", "dues"):
            s = Submission.model_validate({**APPLICANT["submission"], field: None})
            with self.assertRaises(scoring.MissingModelInput, msg=field):
                scoring.score_submission("Swiggy", s)
        s = Submission.model_validate({**APPLICANT["submission"], "dues": []})  # "no dues" is a real value
        self.assertTrue(300 <= scoring.score_submission("Swiggy", s) <= 900)

    def test_missing_income_gives_no_model_score_in_workflow(self):
        with mock.patch.object(financial_analysis, "run", Recorder(fin_out())), \
                mock.patch.object(fraud_detection, "run", Recorder(fraud_out())), \
                mock.patch.object(credit_risk, "run", Recorder(credit_out())), \
                mock.patch.object(recommendation, "run", Recorder(rec_out())):
            r = run({**APPLICANT, "submission": {**APPLICANT["submission"], "monthly_income": None}})
        ml = r["steps"]["ml_score"]
        self.assertEqual((ml["status"], ml["error"]["code"]), ("failed", "model_score_unavailable"))
        self.assertIn("missing monthly income", ml["error"]["message"])
        self.assertIsNone(r["report"]["overview"]["model_credit_score"])
        self.assertFalse(any("Model score" in x for x in r["report"]["review"]["reasons"]))  # no phantom disagreement

    def test_real_model_scores_a_submission(self):
        score = scoring.score_submission("Swiggy", Submission.model_validate(APPLICANT["submission"]))
        self.assertTrue(300 <= score <= 900, score)


class FlaskRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import app as service
        cls.client = service.app.test_client()

    def post(self, body, addr="127.0.0.1"):
        return self.client.post("/workflows/credit-assessment", json=body, environ_base={"REMOTE_ADDR": addr})

    def test_route(self):
        with mock.patch.object(financial_analysis, "run", Recorder(fin_out())), \
                mock.patch.object(fraud_detection, "run", Recorder(fraud_out())), \
                mock.patch.object(credit_risk, "run", Recorder(credit_out())), \
                mock.patch.object(scoring, "score_submission", mock.Mock(return_value=MODEL_SCORE)):
            r = self.post(APPLICANT)
        self.assertEqual(r.status_code, 200, r.json)
        self.assertEqual(r.json["report"]["outcome"], "ready_for_decision")
        self.assertEqual(self.post(APPLICANT, addr="10.0.0.1").status_code, 403)
        self.assertEqual(self.post({"submission": {}}).json["code"], "insufficient_data")
        self.assertEqual(self.post({"platform": "x"}).json["code"], "invalid_input")


if __name__ == "__main__":
    unittest.main()
