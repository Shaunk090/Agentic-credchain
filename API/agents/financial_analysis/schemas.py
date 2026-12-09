"""Input, metric and output models for the Financial Analysis Agent.

Missing values are None ("unknown"), never 0, so the LLM can tell
"earns nothing" apart from "income not provided".
"""
from datetime import date
from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

RiskLevel = Literal["low", "moderate", "high", "very_high"]
Assessment = Literal["strong", "adequate", "weak", "insufficient_data"]
Priority = Literal["high", "medium", "low"]
Confidence = Literal["high", "medium", "low"]
Impact = Literal["positive", "negative", "neutral"]

# Figures an observation can cite as evidence. Must match FinancialMetrics
# fields (plus "platform" and "dues"); a test checks they stay in sync.
EvidenceField = Literal[
    "monthly_income", "total_monthly_dues", "disposable_income", "debt_to_income",
    "due_count", "late_payment_count", "late_payment_ratio", "late_amount_share",
    "average_days_late", "max_days_late", "largest_due_share", "effective_hourly_income",
    "employment_duration_years", "weekly_hours", "platform_rating", "platform", "dues",
]


# ---------------------------------------------------------------- input


class Due(BaseModel):
    model_config = ConfigDict(extra="ignore")

    title: Optional[str] = None
    organization: Optional[str] = None
    amount: Optional[float] = Field(default=None, ge=0)
    due_date: Optional[date] = None
    is_late: Optional[bool] = None
    days_late: Optional[int] = Field(default=None, ge=0)


class FinancialProfile(BaseModel):
    """An applicant's financial details. Contains no identity data (name,
    Aadhaar, PAN, contact details) - the backend never sends it.
    None means "not provided"; dues=None means dues were not reported at all,
    dues=[] means the applicant reported having none."""

    model_config = ConfigDict(extra="ignore")

    platform: Optional[str] = None
    monthly_income: Optional[float] = None
    employment_duration_years: Optional[float] = Field(default=None, ge=0)
    weekly_hours: Optional[float] = Field(default=None, ge=0, le=168)
    platform_rating: Optional[float] = Field(default=None, ge=0, le=5)  # 1-5 stars
    dues: Optional[List[Due]] = None
    verification_status: Optional[str] = None


# ---------------------------------------------------------------- metrics


class FinancialMetrics(BaseModel):
    """Figures computed exactly in code for the LLM to interpret.
    None means it could not be computed from the data provided."""

    monthly_income: Optional[float]
    total_monthly_dues: Optional[float]
    disposable_income: Optional[float]  # income minus dues (living expenses not collected)
    debt_to_income: Optional[float]  # dues / income
    due_count: Optional[int]
    late_payment_count: Optional[int]
    late_payment_ratio: Optional[float]  # late dues / dues with a known status
    late_amount_share: Optional[float]  # share of dues amount that was paid late
    average_days_late: Optional[float]  # across late dues only
    max_days_late: Optional[int]
    largest_due_share: Optional[float]  # largest single due / total dues
    effective_hourly_income: Optional[float]  # income / monthly hours
    employment_duration_years: Optional[float]
    weekly_hours: Optional[float]
    platform_rating: Optional[float]  # out of 5


class DataQuality(BaseModel):
    missing_fields: List[str]
    gaps: List[str]
    completeness: Confidence


# ---------------------------------------------------------------- LLM output


class KeyObservation(BaseModel):
    observation: str = Field(description="What stands out, in one sentence")
    explanation: str = Field(description="Why it matters for this applicant's creditworthiness, in one or two sentences")
    impact: Impact = Field(description="Effect on creditworthiness")
    evidence: List[EvidenceField] = Field(description="The figures this observation is based on; only ones that are available (not null)")


class SectionAssessment(BaseModel):
    assessment: Assessment
    explanation: str = Field(description="Two or three sentences citing the figures behind the assessment")


class Recommendation(BaseModel):
    action: str = Field(description="A concrete, realistic step the applicant can take")
    rationale: str = Field(description="Which weakness it addresses and how it would help")
    priority: Priority


class FinancialInsights(BaseModel):
    summary: str = Field(description="Three or four sentence overview of the applicant's financial position")
    risk_level: RiskLevel
    risk_explanation: str = Field(description="Why this risk level was chosen, naming the deciding factors")
    key_observations: List[KeyObservation] = Field(description="Three to six most important observations, most important first")
    income: SectionAssessment
    debt_and_obligations: SectionAssessment
    payment_history: SectionAssessment
    employment_stability: SectionAssessment
    recommendations: List[Recommendation] = Field(description="Two to four recommendations, most important first")
    data_limitations: List[str] = Field(description="How missing or unverified data limits these conclusions; empty if none")
    confidence: Confidence = Field(description="Confidence in this analysis given the data available")
