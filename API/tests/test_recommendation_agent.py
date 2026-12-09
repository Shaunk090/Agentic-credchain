"""Tests for the Recommendation Agent. Claude is replaced with stubs.

Run from the API folder:  python -m unittest discover -s tests -v
"""
import copy
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agents import AGENTS, errors, llm  # noqa: E402
from agents.recommendation import run  # noqa: E402
from agents.recommendation.prompts import SYSTEM_PROMPT, build_user_prompt  # noqa: E402
from agents.recommendation.schemas import CreditAssessmentReport, RecommendationInput  # noqa: E402

INPUT = {
    "platform": "Swiggy",
    "key_figures": {"monthly_income": 25000, "total_monthly_dues": 10000, "emi_headroom": 2500},
    "financial_analysis": {"risk_level": "moderate", "summary": "fin"},
    "fraud_check": {"suspicion_level": "none", "findings": []},
    "fraud_investigation": None,
    "credit_risk": {"risk_level": "moderate", "suggested_action": "proceed_with_conditions"},
    "ml_credit_score": {"value": 612.4, "scale": "300-900", "band": "Fair"},
    "routing": {"required": False, "status": "ready_for_decision", "priority": "none", "reasons": []},
    "unavailable": {},
}


def report(rec="approve_with_conditions", sources=("credit_risk",), text="Dues take 40% of income.", limitations=()):
    point = {"title": "Manageable dues", "explanation": text, "sources": list(sources)}
    return CreditAssessmentReport.model_validate({
        "executive_summary": "Steady earner.", "overall_recommendation": rec, "recommendation_explanation": "Because.",
        "strengths": [point], "weaknesses": [point],
        "risks": [{**point, "likelihood": "low", "impact": "medium", "mitigation": "Verify statement"}],
        "recommendations_for_lender": [{"action": "Verify bank statement", "rationale": "r", "priority": "high"}],
        "recommendations_for_applicant": [{"action": "Pay rent on time", "rationale": "r", "priority": "medium"}],
        "agreement_between_assessments": "All agree.", "data_limitations": list(limitations), "confidence": "medium",
    })


def stub(*replies):
    calls = []

    def fake(**kwargs):
        calls.append(kwargs)
        reply = replies[len(calls) - 1]
        if isinstance(reply, Exception):
            raise reply
        return llm.LLMResult(output=reply, model="claude-opus-5-5", request_id="r", usage={"input_tokens": 1, "output_tokens": 1})
    fake.calls = calls
    return fake


class RecommendationTests(unittest.TestCase):
    def test_report_with_model_score_attached_by_code(self):
        fake = stub(report())
        with mock.patch.object(llm, "structured_call", fake):
            r = run(INPUT)
        self.assertIn("recommendation", AGENTS)
        self.assertEqual(r["credit_score"], {"value": 612.4, "scale": "300-900", "band": "Fair", "source": "random_forest_model"})
        self.assertEqual(r["report"]["overall_recommendation"], "approve_with_conditions")
        self.assertEqual(r["components_used"], ["credit_risk", "financial_analysis", "fraud_check", "ml_credit_score"])
        self.assertEqual(r["warnings"], [])
        self.assertIs(fake.calls[0]["output_model"], CreditAssessmentReport)

    def test_llm_has_no_way_to_output_a_score(self):
        fields = set(CreditAssessmentReport.model_fields)
        self.assertFalse({f for f in fields if "score" in f})
        prompt = build_user_prompt(RecommendationInput.model_validate(INPUT))
        self.assertNotIn("612", prompt)  # only the band is shown to the LLM
        self.assertIn("band: Fair (score attached separately)", prompt)
        self.assertIn("Never state, estimate, adjust or invent a credit score", SYSTEM_PROMPT)

    def test_invented_score_rejected_then_removed(self):
        bad = report(text="We estimate a credit score near 700 for this applicant.")
        fake = stub(bad, bad)
        with mock.patch.object(llm, "structured_call", fake):
            r = run(INPUT)
        self.assertIn("mentions a score of 700", fake.calls[1]["prompt"])
        self.assertIn("[score removed]", r["report"]["strengths"][0]["explanation"])
        self.assertNotIn("700", str(r["report"]))
        self.assertTrue(any("not produced by the model were removed" in w for w in r["warnings"]))

    def test_model_score_and_money_amounts_allowed(self):
        ok = report(text="The model score of 612 is in the Fair band; dues of INR 600 and INR 1,500 lower the score.")
        fake = stub(ok)
        with mock.patch.object(llm, "structured_call", fake):
            r = run(INPUT)
        self.assertEqual(len(fake.calls), 1)
        self.assertEqual(r["warnings"], [])

    def test_routed_to_review_cannot_be_approved(self):
        inp = copy.deepcopy(INPUT)
        inp["routing"] = {"required": True, "status": "awaiting_human_review", "priority": "high", "reasons": ["High suspicion."]}
        fake = stub(report("approve_with_conditions"), report("refer_for_human_review"))
        with mock.patch.object(llm, "structured_call", fake):
            r = run(inp)
        self.assertIn("routed for human review", fake.calls[1]["prompt"])
        self.assertEqual(r["report"]["overall_recommendation"], "refer_for_human_review")
        with mock.patch.object(llm, "structured_call", stub(report("approve"), report("approve"))):
            r = run(inp)
        self.assertEqual(r["report"]["overall_recommendation"], "refer_for_human_review")
        self.assertTrue(any("changed from 'approve'" in w for w in r["warnings"]))

    def test_must_match_credit_risk_action(self):
        fake = stub(report("approve"), report("approve_with_conditions"))  # credit says proceed_with_conditions
        with mock.patch.object(llm, "structured_call", fake):
            run(INPUT)
        self.assertIn("suggests 'proceed_with_conditions'", fake.calls[1]["prompt"])

    def test_sources_must_have_produced_output(self):
        fake = stub(report(sources=["fraud_investigation", "credit_risk"]), report())
        with mock.patch.object(llm, "structured_call", fake):
            run(INPUT)
        self.assertIn("cites fraud_investigation, which produced no output", fake.calls[1]["prompt"])

    def test_missing_components_acknowledged(self):
        inp = copy.deepcopy(INPUT)
        inp["credit_risk"] = None
        inp["unavailable"]["credit_risk"] = "llm_unavailable"
        fake = stub(report(sources=["financial_analysis"]), report(sources=["financial_analysis"], limitations=["No credit risk."]))
        with mock.patch.object(llm, "structured_call", fake):
            run(inp)
        self.assertIn("credit_risk unavailable but data_limitations is empty", fake.calls[1]["prompt"])

    def test_works_without_model_score(self):
        inp = {**INPUT, "ml_credit_score": None}
        with mock.patch.object(llm, "structured_call", stub(report())):
            self.assertIsNone(run(inp)["credit_score"])

    def test_nothing_to_combine(self):
        inp = {**INPUT, "financial_analysis": None, "fraud_check": None, "credit_risk": None, "ml_credit_score": None}
        with mock.patch.object(llm, "structured_call", stub()), self.assertRaises(errors.InsufficientData):
            run(inp)

    def test_errors_propagate(self):
        with mock.patch.object(llm, "structured_call", stub(errors.LLMUnavailable("down"))), self.assertRaises(errors.LLMUnavailable):
            run(INPUT)


if __name__ == "__main__":
    unittest.main()
