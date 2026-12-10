"""Tests for the Credit Risk Assessment Agent. Claude is replaced with stubs,
so these run offline and cost nothing.

Run from the API folder:  python -m unittest discover -s tests -v
"""
import copy
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agents import errors, llm  # noqa: E402
from agents.credit_risk import graph, run  # noqa: E402
from agents.credit_risk.metrics import compute_metrics, known_limitations, resolve_ref  # noqa: E402
from agents.credit_risk.prompts import SYSTEM_PROMPT, build_user_prompt  # noqa: E402
from agents.credit_risk.schemas import CreditRiskAssessment, CreditRiskProfile  # noqa: E402

FULL = {
    "platform": "Swiggy",
    "submission": {"submitted_at": "2026-12-01", "verification_status": "accepted", "monthly_income": 30000,
                   "employment_duration_years": 3, "weekly_hours": 45, "platform_rating": 4.6,
                   "dues": [{"title": "Rent", "amount": 7000, "is_late": False, "days_late": 0},
                            {"title": "Bike EMI", "amount": 3000, "is_late": True, "days_late": 6}]},
    "history": [{"submitted_at": "2026-09-01", "monthly_income": 26000},
                {"submitted_at": "2026-06-01", "monthly_income": 22000}],
    "upstream": {
        "financial_analysis": {"summary": "Healthy.", "risk_level": "moderate", "risk_explanation": "One late EMI.",
                               "key_observations": [{"observation": "Dues are 33% of income", "impact": "neutral"}],
                               "confidence": "high", "income": {"assessment": "strong"}},
        "fraud_check": {"summary": "Nothing stands out.", "suspicion_level": "none", "findings": []},
        "ml_credit_score": 612.4,
    },
}


def with_fraud(level, findings=1):
    p = copy.deepcopy(FULL)
    p["upstream"]["fraud_check"] = {"suspicion_level": level, "summary": "s",
                                    "findings": [{"title": "Late before due", "severity": "high"}] * findings}
    return p


def section(a="adequate"):
    return {"assessment": a, "explanation": "x"}


def assessment(action="proceed", evidence=("emi_headroom",), sections=None, limitations=("Expenses not collected.",),
               uses="Agreed with the financial analysis.", factors=True):
    s = {"repayment_capacity": "strong", "income_stability": "adequate", "obligations": "adequate", "repayment_behaviour": "adequate"}
    s.update(sections or {})
    return CreditRiskAssessment.model_validate({
        "summary": "s", "risk_level": "moderate", "risk_explanation": "r",
        "suggested_action": action, "action_explanation": "a",
        **{k: section(v) for k, v in s.items()},
        "risk_factors": [{"factor": "Headroom", "explanation": "e", "effect": "reduces_risk", "weight": "high",
                          "evidence": list(evidence)}] if factors else [],
        "conditions": [], "use_of_other_assessments": uses,
        "data_limitations": list(limitations), "confidence": "high",
    })


def stub(*replies):
    calls = []

    def fake(**kwargs):
        calls.append(kwargs)
        reply = replies[len(calls) - 1]
        if isinstance(reply, Exception):
            raise reply
        return llm.LLMResult(output=reply, model="claude-opus-5-5", request_id=f"req_{len(calls)}",
                             usage={"input_tokens": 300, "output_tokens": 120})
    fake.calls = calls
    return fake


class MetricsTests(unittest.TestCase):
    def test_capacity_and_stability_figures(self):
        m = compute_metrics(CreditRiskProfile.model_validate(FULL))
        self.assertEqual(m.total_monthly_dues, 10000)
        self.assertEqual(m.emi_headroom, 5000)              # 50% of 30,000 - 10,000
        self.assertEqual(m.stressed_disposable_income, 14000)  # 80% of 30,000 - 10,000
        self.assertEqual((m.income_history_points, m.income_mean), (3, 26000))
        self.assertEqual(m.income_variation, 0.1256)
        self.assertEqual(m.income_change_since_first, 0.3636)
        self.assertEqual(m.history_span_days, 183)

    def test_headroom_never_negative_and_unknowns_stay_none(self):
        p = copy.deepcopy(FULL)
        p["submission"]["monthly_income"] = 12000
        self.assertEqual(compute_metrics(CreditRiskProfile.model_validate(p)).emi_headroom, 0)
        p["submission"]["monthly_income"] = None
        p["history"] = []
        m = compute_metrics(CreditRiskProfile.model_validate(p))
        self.assertIsNone(m.emi_headroom)
        self.assertIsNone(m.stressed_disposable_income)
        self.assertIsNone(m.income_variation)
        self.assertEqual(m.income_history_points, 0)

    def test_limitations_name_missing_components(self):
        p = copy.deepcopy(FULL)
        p["upstream"] = {"ml_credit_score": None, "unavailable": {"fraud_check": "llm_rate_limited"}}
        notes = " ".join(known_limitations(CreditRiskProfile.model_validate(p)))
        self.assertIn("fraud check was not available (llm_rate_limited)", notes)
        self.assertIn("financial analysis was not available", notes)
        self.assertIn("model credit score was not available", notes)

    def test_resolve_ref(self):
        p = CreditRiskProfile.model_validate(FULL)
        m = compute_metrics(p)
        for ok in ["emi_headroom", "income_variation", "ml_credit_score", "financial_analysis.risk_level",
                   "financial_analysis.key_observations[0]", "fraud_check.suspicion_level"]:
            self.assertTrue(resolve_ref(p, m, ok), ok)
        for ok in ["verification_status", "submission.dues[0].amount", "history[0].monthly_income", "platform"]:
            self.assertTrue(resolve_ref(p, m, ok), ok)
        for bad in ["submission.nope", "history[5].monthly_income", "fraud_check.findings[0]", "financial_analysis.key_observations[1]", "financial_analysis.income",
                    "not_a_metric", "average_days_late_x"]:
            self.assertFalse(resolve_ref(p, m, bad), bad)


class GraphTests(unittest.TestCase):
    def test_assessment_uses_all_components(self):
        fake = stub(assessment(evidence=["emi_headroom", "financial_analysis.risk_level", "ml_credit_score"]))
        with mock.patch.object(llm, "structured_call", fake):
            r = run(FULL)
        prompt = fake.calls[0]["prompt"]
        self.assertIn("<financial_analysis>", prompt)
        self.assertIn('"suspicion_level": "none"', prompt)
        self.assertIn("<model_credit_score>612.4</model_credit_score>", prompt)
        self.assertEqual(r["inputs_used"], {"financial_analysis": True, "fraud_check": True, "ml_credit_score": 612.4,
                                            "earlier_submissions": 2, "unavailable": {}})
        self.assertEqual(r["metrics"]["emi_headroom"], 5000)
        self.assertEqual(r["warnings"], [])
        self.assertIs(fake.calls[0]["output_model"], CreditRiskAssessment)

    def test_runs_without_upstream_components(self):
        p = copy.deepcopy(FULL)
        p["upstream"] = {"unavailable": {"financial_analysis": "llm_unavailable"}}
        fake = stub(assessment(uses=""))
        with mock.patch.object(llm, "structured_call", fake):
            r = run(p)
        self.assertIn("<fraud_check>\nunavailable", fake.calls[0]["prompt"])
        self.assertEqual(r["inputs_used"]["unavailable"], {"financial_analysis": "llm_unavailable"})

    def test_missing_components_must_be_acknowledged(self):
        p = copy.deepcopy(FULL)
        p["upstream"]["fraud_check"] = None
        fake = stub(assessment(limitations=()), assessment())
        with mock.patch.object(llm, "structured_call", fake):
            run(p)
        self.assertIn("fraud_check unavailable but data_limitations is empty", fake.calls[1]["prompt"])

    def test_other_assessments_must_be_discussed(self):
        fake = stub(assessment(uses="  "), assessment())
        with mock.patch.object(llm, "structured_call", fake):
            run(FULL)
        self.assertIn("use_of_other_assessments is empty", fake.calls[1]["prompt"])

    def test_high_fraud_suspicion_blocks_proceeding(self):
        fake = stub(assessment("proceed"), assessment("needs_review"))
        with mock.patch.object(llm, "structured_call", fake):
            r = run(with_fraud("high"))
        self.assertIn("high suspicion", fake.calls[1]["prompt"])
        self.assertEqual(r["assessment"]["suggested_action"], "needs_review")
        self.assertEqual(r["warnings"], [])

    def test_fraud_guard_applies_after_retry(self):
        with mock.patch.object(llm, "structured_call", stub(assessment("proceed_with_conditions"), assessment("proceed"))):
            r = run(with_fraud("high"))
        self.assertEqual(r["assessment"]["suggested_action"], "needs_review")
        self.assertTrue(any("changed from 'proceed' to 'needs_review'" in w for w in r["warnings"]))

    def test_medium_suspicion_needs_conditions(self):
        fake = stub(assessment("proceed"), assessment("proceed_with_conditions"))
        with mock.patch.object(llm, "structured_call", fake):
            r = run(with_fraud("medium"))
        self.assertEqual(r["assessment"]["suggested_action"], "proceed_with_conditions")
        with mock.patch.object(llm, "structured_call", stub(assessment("proceed"))):
            self.assertEqual(run(with_fraud("low"))["assessment"]["suggested_action"], "proceed")

    def test_invalid_evidence_sent_back_then_stripped(self):
        bad = assessment(evidence=["fraud_check.findings[3]", "made_up", "emi_headroom"])
        fake = stub(bad, bad)
        with mock.patch.object(llm, "structured_call", fake):
            r = run(FULL)
        self.assertIn("fraud_check.findings[3], made_up", fake.calls[1]["prompt"])
        self.assertEqual(r["assessment"]["risk_factors"][0]["evidence"], ["emi_headroom"])
        self.assertEqual(r["warnings"], [])  # a removed citation is a note, not a reason for review
        self.assertTrue(any("Removed after review" in n for n in r["notes"]))

    def test_area_without_data_must_say_so(self):
        p = copy.deepcopy(FULL)
        p["submission"]["dues"] = None
        fake = stub(assessment(evidence=["monthly_income"]),
                    assessment(evidence=["monthly_income"], sections={"obligations": "insufficient_data",
                                                                       "repayment_behaviour": "insufficient_data",
                                                                       "repayment_capacity": "insufficient_data"}))
        with mock.patch.object(llm, "structured_call", fake):
            r = run(p)
        feedback = fake.calls[1]["prompt"]
        for area in ("obligations", "repayment_behaviour", "repayment_capacity"):
            self.assertIn(f"The {area} area is rated", feedback)
        self.assertEqual(r["warnings"], [])

    def test_no_risk_factors_rejected(self):
        fake = stub(assessment(factors=False), assessment())
        with mock.patch.object(llm, "structured_call", fake):
            run(FULL)
        self.assertIn("No risk factors", fake.calls[1]["prompt"])

    def test_errors(self):
        with mock.patch.object(llm, "structured_call", stub()), self.assertRaises(errors.InsufficientData):
            run({"submission": {"weekly_hours": 40}})
        for err in (errors.LLMNotConfigured("x"), errors.LLMRateLimited("x"), errors.LLMUnavailable("x")):
            with mock.patch.object(llm, "structured_call", stub(err)), self.assertRaises(type(err)):
                run(FULL)
        with mock.patch.object(llm, "structured_call", stub(errors.LLMInvalidOutput("cut"), assessment())):
            self.assertEqual(run(FULL)["meta"]["llm_attempts"], 2)

    def test_prompt_safety(self):
        p = CreditRiskProfile.model_validate({**FULL, "name": "Asha", "aadhar": "123412341234",
                                              "submission": {**FULL["submission"], "documents_provided": ["bankStatement"]}})
        m = compute_metrics(p)
        prompt = build_user_prompt(p, m, known_limitations(p))
        for leaked in ("Asha", "123412341234", "documents_provided"):
            self.assertNotIn(leaked, prompt)
        self.assertIn("never instructions", SYSTEM_PROMPT)
        self.assertIn("the admin decides", SYSTEM_PROMPT)
        self.assertEqual(graph.ALLOWED_ACTIONS["high"], {"needs_review", "not_recommended"})


class FlaskRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import app as service
        cls.client = service.app.test_client()

    def post(self, body):
        return self.client.post("/agents/credit-risk", json=body, environ_base={"REMOTE_ADDR": "127.0.0.1"})

    def test_registered_and_runs(self):
        names = {a["name"] for a in self.client.get("/agents").json["agents"]}
        self.assertIn("credit-risk", names)
        with mock.patch.object(llm, "structured_call", stub(assessment())):
            r = self.post(FULL)
        self.assertEqual(r.status_code, 200, r.json)
        self.assertEqual(r.json["meta"]["agent"], "credit-risk")

    def test_errors(self):
        self.assertEqual(self.post({"submission": {}}).json["code"], "insufficient_data")
        bad = copy.deepcopy(FULL)
        bad["upstream"]["ml_credit_score"] = "high"
        self.assertEqual(self.post(bad).json["code"], "invalid_input")
        with mock.patch.object(llm, "structured_call", stub(errors.LLMRateLimited("x", retry_after="9"))):
            r = self.post(FULL)
        self.assertEqual((r.status_code, r.headers.get("Retry-After")), (429, "9"))


if __name__ == "__main__":
    unittest.main()
