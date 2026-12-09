"""Input and output models for the Fraud Investigation Agent: a deeper second
look at the findings of the Fraud Detection Agent, run only when it found
something worth investigating."""
from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from ..credit_risk.schemas import FinancialAnalysisInput
from ..financial_analysis.schemas import Confidence
from ..fraud_detection.schemas import Flag, Submission

Outcome = Literal["concerns_confirmed", "likely_benign", "inconclusive"]
Verdict = Literal["supported", "explained", "unclear"]
DocumentType = Literal["dueCertificates", "ratingsImage", "joiningCertificate", "weeklyWorkHoursPdf", "bankStatement", "other"]


class _Loose(BaseModel):
    model_config = ConfigDict(extra="ignore")


class FraudFinding(_Loose):
    category: Optional[str] = None
    title: str = ""
    explanation: str = ""
    severity: Optional[str] = None
    evidence: List[str] = Field(default_factory=list)
    innocent_explanation: str = ""
    verification_step: str = ""


class FraudAssessmentInput(_Loose):
    summary: str = ""
    suspicion_level: Optional[str] = None
    suspicion_explanation: str = ""
    findings: List[FraudFinding] = Field(default_factory=list)


class InvestigationProfile(_Loose):
    platform: Optional[str] = None
    submission: Submission
    history: List[Submission] = Field(default_factory=list)
    fraud_assessment: FraudAssessmentInput
    automated_checks: List[Flag] = Field(default_factory=list)
    financial_analysis: Optional[FinancialAnalysisInput] = None


class FindingReview(BaseModel):
    finding_index: int = Field(description="Zero-based index of the fraud finding reviewed")
    verdict: Verdict = Field(description="supported: the data backs the concern; explained: an honest explanation fits the data; unclear: cannot tell without documents")
    reasoning: str = Field(description="What in the data supports or explains it")
    evidence: List[str] = Field(description="Automated check ids and/or field paths examined")


class ChecklistItem(BaseModel):
    item: str = Field(description="What to verify")
    document: DocumentType = Field(description="Which uploaded document to check it against")
    what_to_look_for: str = Field(description="What would confirm or rule out the concern")


class InvestigationReport(BaseModel):
    summary: str = Field(description="Two or three sentences for the reviewing admin")
    outcome: Outcome
    outcome_explanation: str = Field(description="Why this outcome, naming the deciding findings")
    finding_reviews: List[FindingReview] = Field(description="One review for every fraud finding")
    verification_checklist: List[ChecklistItem] = Field(description="Specific checks for the admin, most important first")
    questions_for_applicant: List[str] = Field(description="Neutral questions the admin could ask to clarify; empty if none")
    confidence: Confidence
