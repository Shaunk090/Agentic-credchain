"""Tests for the Fraud Investigation Agent. Claude is replaced with stubs.

Run from the API folder:  python -m unittest discover -s tests -v
"""
import copy
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agents import AGENTS, errors, llm  # noqa: E402
from agents.fraud_investigation import run  # noqa: E402
from agents.fraud_investigation.prompts import SYSTEM_PROMPT, build_user_prompt  # noqa: E402
from agents.fraud_investigation.schemas import InvestigationProfile, InvestigationReport  # noqa: E402

PROFILE = {
    "platform": "Zomato",
    "submission": {"submitted_at": "2026-12-01", "monthly_income": 60000, "weekly_hours": 10,
                   "dues": [{"title": "Loan", "amount": 5000, "due_date": "2026-12-10", "is_late": True, "days_late": 5}]},
    "history": [{"submitted_at": "2026-11-10", "verification_status": "rejected", "monthly_income": 20000}],
    "fraud_assessment": {
        "suspicion_level": "medium", "summary": "Two issues.",
        "findings": [
            {"title": "Late before due", "severity": "high", "category": "inconclusive",
             "evidence": ["late_before_due:dues[0]"], "verification_step": "Check due certificate"},
            {"title": "Income tripled", "severity": "medium", "evidence": ["income_changed_sharply"]}]},
    "automated_checks": [
        {"id": "late_before_due:dues[0]", "category": "inconsistency", "detail": "d", "fields": ["submission.dues[0].is_late"]},
        {"id": "income_changed_sharply", "category": "history_change", "detail": "d", "fields": ["submission.monthly_income"]}],
    "financial_analysis": {"risk_level": "moderate", "summary": "ok"},
}


def report(outcome="inconclusive", reviews=((0, "unclear"), (1, "explained")), evidence=("late_before_due:dues[0]",), checklist=True):
    return InvestigationReport.model_validate({
        "summary": "s", "outcome": outcome, "outcome_explanation": "e",
        "finding_reviews": [{"finding_index": i, "verdict": v, "reasoning": "r", "evidence": list(evidence)} for i, v in reviews],
        "verification_checklist": [{"item": "Due date of loan", "document": "dueCertificates", "what_to_look_for": "date"}] if checklist else [],
        "questions_for_applicant": ["When was the loan due?"], "confidence": "medium",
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


class InvestigationTests(unittest.TestCase):
    def test_registered(self):
        self.assertIn("fraud-investigation", AGENTS)

    def test_report(self):
        fake = stub(report())
        with mock.patch.object(llm, "structured_call", fake):
            r = run(PROFILE)
        self.assertEqual(r["investigation"]["outcome"], "inconclusive")
        self.assertEqual(r["findings_investigated"], 2)
        self.assertTrue(r["meta"]["run_id"])
        self.assertIs(fake.calls[0]["output_model"], InvestigationReport)
        prompt = fake.calls[0]["prompt"]
        self.assertIn("[0] (high, inconclusive) Late before due", prompt)
        self.assertIn("late_before_due:dues[0] [inconsistency]", prompt)

    def test_every_finding_reviewed_once(self):
        fake = stub(report(reviews=((0, "unclear"), (0, "unclear"), (5, "supported"))), report())
        with mock.patch.object(llm, "structured_call", fake):
            run(PROFILE)
        fb = fake.calls[1]["prompt"]
        self.assertIn("Findings [1] were not reviewed", fb)
        self.assertIn("reviewed more than once", fb)
        self.assertIn("indexes [5]", fb)

    def test_outcome_must_match_verdicts(self):
        fake = stub(report("likely_benign", reviews=((0, "supported"), (1, "explained"))), report())
        with mock.patch.object(llm, "structured_call", fake):
            run(PROFILE)
        self.assertIn("'likely_benign' but high-severity finding(s) [0]", fake.calls[1]["prompt"])
        fake = stub(report("concerns_confirmed", reviews=((0, "explained"), (1, "unclear"))), report())
        with mock.patch.object(llm, "structured_call", fake):
            run(PROFILE)
        self.assertIn("no finding is 'supported'", fake.calls[1]["prompt"])

    def test_contradictory_outcome_becomes_inconclusive(self):
        bad = report("likely_benign", reviews=((0, "supported"), (1, "explained")))
        with mock.patch.object(llm, "structured_call", stub(bad, bad)):
            r = run(PROFILE)
        self.assertEqual(r["investigation"]["outcome"], "inconclusive")
        self.assertTrue(any("changed from 'likely_benign' to 'inconclusive'" in w for w in r["warnings"]))

    def test_invalid_evidence_and_empty_checklist(self):
        bad = report(evidence=("made_up", "submission.monthly_income"), checklist=False)
        fake = stub(bad, bad)
        with mock.patch.object(llm, "structured_call", fake):
            r = run(PROFILE)
        self.assertIn("cites made_up", fake.calls[1]["prompt"])
        self.assertIn("checklist is empty", fake.calls[1]["prompt"])
        self.assertEqual(r["investigation"]["finding_reviews"][0]["evidence"], ["submission.monthly_income"])

    def test_nothing_to_investigate(self):
        p = copy.deepcopy(PROFILE)
        p["fraud_assessment"]["findings"] = []
        with mock.patch.object(llm, "structured_call", stub()), self.assertRaises(errors.InsufficientData):
            run(p)

    def test_errors_propagate(self):
        with mock.patch.object(llm, "structured_call", stub(errors.LLMUnavailable("down"))), self.assertRaises(errors.LLMUnavailable):
            run(PROFILE)

    def test_prompt_safety(self):
        self.assertIn("you do not decide that fraud occurred", SYSTEM_PROMPT)
        self.assertIn("never claim what they contain", SYSTEM_PROMPT)
        prompt = build_user_prompt(InvestigationProfile.model_validate({**PROFILE, "name": "Asha"}))
        self.assertNotIn("Asha", prompt)


if __name__ == "__main__":
    unittest.main()
