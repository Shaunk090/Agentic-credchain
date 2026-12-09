"""Input, check and output models for the Fraud Detection Agent."""
from datetime import date
from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from ..financial_analysis.schemas import Confidence, Due

Category = Literal[
    "inconsistency",            # details contradict each other
    "unusual_payment_pattern",  # dues / late-payment records that look wrong
    "implausible_value",        # a figure that is unlikely for gig work
    "history_change",           # changes versus the applicant's earlier submissions
    "missing_record",           # expected records or documents are absent
]
Severity = Literal["low", "medium", "high"]
SuspicionLevel = Literal["none", "low", "medium", "high"]


# ---------------------------------------------------------------- input


class Submission(BaseModel):
    """One set of submitted financial details. No identity data."""
    model_config = ConfigDict(extra="ignore")

    submitted_at: Optional[date] = None
    verification_status: Optional[str] = None
    monthly_income: Optional[float] = None
    employment_duration_years: Optional[float] = Field(default=None, ge=0)
    weekly_hours: Optional[float] = Field(default=None, ge=0, le=168)
    platform_rating: Optional[float] = Field(default=None, ge=0, le=5)
    dues: Optional[List[Due]] = None
    documents_provided: Optional[List[str]] = None  # document types uploaded (not their contents)


class FraudProfile(BaseModel):
    model_config = ConfigDict(extra="ignore")

    platform: Optional[str] = None
    submission: Submission
    history: List[Submission] = Field(default_factory=list)  # earlier submissions, most recent first


# ---------------------------------------------------------------- automated checks


class Flag(BaseModel):
    """A fact found by an automated check. Not a verdict: the LLM decides
    whether it is actually suspicious."""
    id: str
    category: Category
    detail: str
    fields: List[str]  # field paths involved, e.g. "submission.dues[1].days_late"


# ---------------------------------------------------------------- LLM output


class Finding(BaseModel):
    category: Category
    title: str = Field(description="Short headline, under 12 words")
    explanation: str = Field(description="What is suspicious and why, citing the specific values")
    severity: Severity
    evidence: List[str] = Field(description=(
        "Automated check ids (e.g. 'late_before_due:dues[1]') and/or field paths "
        "(e.g. 'submission.dues[1].days_late', 'history[0].monthly_income') this finding is based on"))
    innocent_explanation: str = Field(description="A plausible honest reason for this, if there is one")
    verification_step: str = Field(description="What the admin should check to confirm or rule it out, e.g. which uploaded document")


class ClearedCheck(BaseModel):
    check_id: str = Field(description="Id of an automated check judged not suspicious")
    reason: str = Field(description="Why it is not a concern for this applicant")


class FraudAssessment(BaseModel):
    summary: str = Field(description="Two or three sentence overview for the reviewing admin")
    suspicion_level: SuspicionLevel
    suspicion_explanation: str = Field(description="Why this level was chosen, naming the deciding findings")
    findings: List[Finding] = Field(description="Suspicious items, most serious first; empty if none")
    cleared_checks: List[ClearedCheck] = Field(description="Every automated check not used as evidence in a finding, with the reason it was cleared")
    recommended_actions: List[str] = Field(description="Overall next steps for the admin, most important first")
    data_limitations: List[str] = Field(description="What the agent could not check and how that limits these conclusions")
    confidence: Confidence
