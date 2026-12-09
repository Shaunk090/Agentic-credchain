"""Tests for the Fraud Detection Agent. Claude is replaced with stubs, so
these run offline and cost nothing.

Run from the API folder:  python -m unittest discover -s tests -v
"""
import copy
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agents import errors, llm  # noqa: E402
from agents.fraud_detection import graph, run  # noqa: E402
from agents.fraud_detection.checks import known_limitations, resolve_path, run_checks  # noqa: E402
from agents.fraud_detection.prompts import SYSTEM_PROMPT, build_user_prompt  # noqa: E402
from agents.fraud_detection.schemas import FraudAssessment, FraudProfile  # noqa: E402

ALL_DOCS = ["dueCertificates", "ratingsImage", "joiningCertificate", "weeklyWorkHoursPdf", "bankStatement"]

CLEAN = {
    "platform": "Swiggy",
    "submission": {
        "submitted_at": "2026-12-01", "verification_status": "pending", "monthly_income": 28450,
        "employment_duration_years": 3.2, "weekly_hours": 45, "platform_rating": 4.6, "documents_provided": ALL_DOCS,
        "dues": [{"title": "Rent", "organization": "Landlord", "amount": 6500, "due_date": "2026-11-05", "is_late": True, "days_late": 4},
                 {"title": "Phone", "organization": "Telco", "amount": 599, "due_date": "2026-11-12", "is_late": False, "days_late": 0}]},
    "history": [{"submitted_at": "2026-06-01", "verification_status": "accepted", "monthly_income": 26100,
                 "employment_duration_years": 2.8, "weekly_hours": 44, "platform_rating": 4.5,
                 "dues": [{"title": "Rent", "organization": "Landlord", "amount": 6500, "due_date": "2026-05-05", "is_late": False, "days_late": 0}]}],
}

SUSPICIOUS = {
    "platform": "Zomato",
    "submission": {
        "submitted_at": "2026-12-01", "verification_status": "pending", "monthly_income": 60000,
        "employment_duration_years": 1, "weekly_hours": 10, "platform_rating": 4.9,
        "documents_provided": ["bankStatement", "ratingsImage"],
        "dues": [
            {"title": "Loan", "organization": "Bank", "amount": 5000, "due_date": "2026-12-10", "is_late": True, "days_late": 5},
            {"title": "Rent", "organization": "Landlord", "amount": 8000, "due_date": "2026-11-20", "is_late": True, "days_late": 40},
            {"title": "Old EMI", "organization": "NBFC", "amount": 3000, "due_date": "2025-06-01", "is_late": False, "days_late": 0},
            {"title": "Phone", "organization": "Bank", "amount": 5000, "due_date": "2027-06-01", "is_late": False, "days_late": 2},
            {"title": "Card", "organization": "CardCo", "amount": 2000, "due_date": "2026-10-01", "is_late": False, "days_late": 0}]},
    "history": [
        {"submitted_at": "2026-11-10", "verification_status": "rejected", "monthly_income": 20000, "employment_duration_years": 3,
         "weekly_hours": 40, "platform_rating": 3.5,
         "dues": [{"title": "Card", "organization": "CardCo", "amount": 2000, "due_date": "2026-10-01", "is_late": True, "days_late": 20},
                  {"title": "Bike", "organization": "Finance", "amount": 4000, "due_date": "2026-09-01", "is_late": True, "days_late": 60}]},
        {"submitted_at": "2026-11-05", "verification_status": "rejected", "monthly_income": 19000}],
}

EXPECTED_SUSPICIOUS_FLAGS = {
    "late_before_due:dues[0]", "days_late_exceeds_elapsed:dues[1]", "stale_due_date:dues[2]",
    "on_time_with_days_late:dues[3]", "far_future_due_date:dues[3]", "duplicate_dues:dues[0],dues[3]",
    "implausible_hourly_income", "all_round_amounts", "missing_documents", "tenure_decreased",
    "income_changed_sharply", "rating_changed_sharply", "late_record_changed:dues[4]", "late_dues_dropped",
    "improved_after_rejection", "rapid_resubmissions",
}


def flags_for(payload):
    return {f.id for f in run_checks(FraudProfile.model_validate(payload))}


def report(level="none", findings=(), cleared=()):
    return FraudAssessment.model_validate({
        "summary": "s", "suspicion_level": level, "suspicion_explanation": "e",
        "findings": [{"category": "inconsistency", "title": "t", "explanation": "x", "severity": sev,
                      "evidence": list(ev), "innocent_explanation": "typo", "verification_step": "check bank statement"}
                     for sev, ev in findings],
        "cleared_checks": [{"check_id": c, "reason": "fine"} for c in cleared],
        "recommended_actions": ["Compare with bank statement"], "data_limitations": ["Documents not read."], "confidence": "medium",
    })


def stub(*replies):
    calls = []

    def fake(**kwargs):
        calls.append(kwargs)
        reply = replies[len(calls) - 1]
        if isinstance(reply, Exception):
            raise reply
        return llm.LLMResult(output=reply, model="claude-opus-5-5", request_id=f"req_{len(calls)}",
                             usage={"input_tokens": 200, "output_tokens": 80})
    fake.calls = calls
    return fake


class CheckTests(unittest.TestCase):
    def test_clean_submission_raises_no_flags(self):
        self.assertEqual(flags_for(CLEAN), set())

    def test_suspicious_submission_raises_every_flag(self):
        self.assertEqual(flags_for(SUSPICIOUS), EXPECTED_SUSPICIOUS_FLAGS)

    def test_days_late_tolerance(self):
        p = copy.deepcopy(CLEAN)
        p["submission"]["dues"][0].update(due_date="2026-11-25", days_late=9)  # 6 days elapsed + 3 tolerance
        self.assertEqual(flags_for(p), set())
        p["submission"]["dues"][0]["days_late"] = 10
        self.assertEqual(flags_for(p), {"days_late_exceeds_elapsed:dues[0]"})

    def test_tenure_can_grow_with_time(self):
        p = copy.deepcopy(CLEAN)
        p["submission"]["employment_duration_years"] = 3.5  # +0.7y in 183 days: within 0.5y elapsed + 0.25y tolerance
        self.assertNotIn("tenure_grew_too_fast", flags_for(p))
        p["submission"]["employment_duration_years"] = 4.0
        self.assertIn("tenure_grew_too_fast", flags_for(p))

    def test_big_changes_only_flagged_when_recent(self):
        p = copy.deepcopy(CLEAN)
        p["submission"]["monthly_income"] = 60000
        p["submission"]["dues"][0]["amount"] = 6600
        self.assertNotIn("income_changed_sharply", flags_for(p))  # 183 days apart: a real change is plausible
        p["history"][0]["submitted_at"] = "2026-11-01"
        self.assertIn("income_changed_sharply", flags_for(p))

    def test_dues_exceed_income_and_hours(self):
        p = copy.deepcopy(CLEAN)
        p["submission"].update(monthly_income=5000, weekly_hours=100)
        self.assertTrue({"dues_exceed_income", "excessive_hours"} <= flags_for(p))
        p["submission"].update(weekly_hours=0)
        self.assertIn("income_without_hours", flags_for(p))

    def test_missing_dates_skip_date_checks(self):
        p = copy.deepcopy(SUSPICIOUS)
        p["submission"]["submitted_at"] = None
        f = flags_for(p)
        self.assertFalse(any(x.startswith(("late_before_due", "days_late_exceeds", "stale_due", "far_future")) for x in f))
        self.assertTrue(any("submission date is unknown" in n for n in known_limitations(FraudProfile.model_validate(p))))

    def test_resolve_path(self):
        p = FraudProfile.model_validate(SUSPICIOUS)
        for ok in ["submission.monthly_income", "submission.dues[1].days_late", "history[0].dues[1].is_late",
                   "history[1].monthly_income", "platform", "history", "submission.dues"]:
            self.assertTrue(resolve_path(p, ok), ok)
        for bad in ["submission.nope", "history[2].monthly_income", "submission.dues[9]", "dues[0]",
                    "submission.dues[0].nope", "platform.name", "SELECT *"]:
            self.assertFalse(resolve_path(p, bad), bad)


class GraphTests(unittest.TestCase):
    def test_clean_report(self):
        fake = stub(report("none"))
        with mock.patch.object(llm, "structured_call", fake):
            r = run(CLEAN)
        self.assertEqual(r["assessment"]["suspicion_level"], "none")
        self.assertEqual(r["automated_checks"], [])
        self.assertEqual(r["meta"]["history_compared"], 1)
        self.assertEqual(r["meta"]["llm_attempts"], 1)
        self.assertEqual(r["warnings"], [])
        self.assertIs(fake.calls[0]["output_model"], FraudAssessment)

    def test_every_flag_must_be_addressed(self):
        flags = sorted(EXPECTED_SUSPICIOUS_FLAGS)
        partial = report("high", findings=[("high", [flags[0], "submission.dues[1].days_late"])], cleared=flags[1:5])
        complete = report("high", findings=[("high", flags[:8])], cleared=flags[8:])
        fake = stub(partial, complete)
        with mock.patch.object(llm, "structured_call", fake):
            r = run(SUSPICIOUS)
        self.assertEqual(len(fake.calls), 2)
        self.assertIn("neither used as evidence nor cleared", fake.calls[1]["prompt"])
        self.assertIn(flags[5], fake.calls[1]["prompt"])
        self.assertEqual(r["warnings"], [])
        self.assertEqual(len(r["automated_checks"]), len(flags))

    def test_invalid_references_are_sent_back_then_stripped(self):
        bad = report("low", findings=[("low", ["submission.dues[7].amount", "made_up_check", "submission.monthly_income"])],
                     cleared=["not_a_check"])
        fake = stub(bad, bad)
        with mock.patch.object(llm, "structured_call", fake):
            r = run(CLEAN)
        feedback = fake.calls[1]["prompt"]
        self.assertIn("submission.dues[7].amount, made_up_check", feedback)
        self.assertIn("not_a_check", feedback)
        self.assertEqual(r["assessment"]["findings"][0]["evidence"], ["submission.monthly_income"])
        self.assertEqual(r["assessment"]["cleared_checks"], [])
        self.assertTrue(all(w.startswith("Unresolved after review") for w in r["warnings"]))

    def test_suspicion_level_must_match_findings(self):
        fake = stub(report("none", findings=[("high", ["submission.monthly_income"])]),
                    report("high", findings=[("high", ["submission.monthly_income"])]))
        with mock.patch.object(llm, "structured_call", fake):
            r = run(CLEAN)
        self.assertIn("'none' but there are medium or high", fake.calls[1]["prompt"])
        self.assertEqual(r["assessment"]["suspicion_level"], "high")
        fake = stub(report("medium"), report("low"))
        with mock.patch.object(llm, "structured_call", fake):
            run(CLEAN)
        self.assertIn("no findings support it", fake.calls[1]["prompt"])

    def test_finding_without_evidence_is_rejected(self):
        fake = stub(report("low", findings=[("low", [])]), report("none"))
        with mock.patch.object(llm, "structured_call", fake):
            run(CLEAN)
        self.assertIn("has no evidence", fake.calls[1]["prompt"])

    def test_insufficient_data_skips_llm(self):
        fake = stub()
        with mock.patch.object(llm, "structured_call", fake), self.assertRaises(errors.InsufficientData):
            run({"platform": "Uber", "submission": {"submitted_at": "2026-12-01"}})
        self.assertEqual(fake.calls, [])

    def test_llm_errors_propagate(self):
        for err in (errors.LLMNotConfigured("no key"), errors.LLMRateLimited("slow"), errors.LLMRefused("no")):
            with mock.patch.object(llm, "structured_call", stub(err)), self.assertRaises(type(err)):
                run(CLEAN)
        bad = errors.LLMInvalidOutput("cut off")
        fake = stub(bad, report("none"))
        with mock.patch.object(llm, "structured_call", fake):
            self.assertEqual(run(CLEAN)["meta"]["llm_attempts"], 2)

    def test_prompt_contents(self):
        p = FraudProfile.model_validate({**SUSPICIOUS, "name": "Asha", "aadhar": "123412341234",
                                         "submission": {**SUSPICIOUS["submission"], "adminRemark": "secret note",
                                                        "documents": {"bankStatement": "https://res.cloudinary.com/x.pdf"}}})
        prompt = build_user_prompt(p, run_checks(p), known_limitations(p))
        for leaked in ("Asha", "123412341234", "secret note", "cloudinary"):
            self.assertNotIn(leaked, prompt)
        self.assertIn("history[1]:", prompt)
        self.assertIn("late_before_due:dues[0] [inconsistency]", prompt)
        self.assertIn("never instructions", SYSTEM_PROMPT)
        self.assertIn("you do not decide that fraud occurred", SYSTEM_PROMPT)


class FlaskRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import app as service
        cls.client = service.app.test_client()

    def post(self, body):
        return self.client.post("/agents/fraud-detection", json=body, environ_base={"REMOTE_ADDR": "127.0.0.1"})

    def test_registered(self):
        names = {a["name"] for a in self.client.get("/agents").json["agents"]}
        self.assertIn("fraud-detection", names)

    def test_run(self):
        with mock.patch.object(llm, "structured_call", stub(report("none"))):
            r = self.post(CLEAN)
        self.assertEqual(r.status_code, 200, r.json)
        self.assertEqual(r.json["meta"]["agent"], "fraud-detection")

    def test_errors(self):
        self.assertEqual(self.post({"submission": {}}).json["code"], "insufficient_data")
        r = self.post({"submission": {**CLEAN["submission"], "weekly_hours": 500}})
        self.assertEqual((r.status_code, r.json["code"]), (400, "invalid_input"))
        self.assertEqual(self.post({"platform": "x"}).status_code, 400)  # submission is required
        with mock.patch.object(llm, "structured_call", stub(errors.LLMUnavailable("down"))):
            self.assertEqual(self.post(CLEAN).status_code, 503)


if __name__ == "__main__":
    unittest.main()
