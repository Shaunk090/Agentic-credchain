"""Input, metric and output models for the Credit Risk Assessment Agent."""
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from ..financial_analysis.schemas import Confidence, FinancialMetrics, RiskLevel, SectionAssessment
from ..fraud_detection.schemas import Submission

SuggestedAction = Literal["proceed", "proceed_with_conditions", "needs_review", "not_recommended"]
Weight = Literal["high", "medium", "low"]
Effect = Literal["increases_risk", "reduces_risk"]


# ---------------------------------------------------------------- upstream outputs
# Results of the other CredChain components, as the backend passes them in.
# Only the parts this agent uses are modelled; anything else is ignored.


class _Loose(BaseModel):
    model_config = ConfigDict(extra="ignore")


class FinancialObservation(_Loose):
    observation: str = ""
    explanation: str = ""
    impact: Optional[str] = None


class FinancialAnalysisInput(_Loose):
    summary: str = ""
    risk_level: Optional[str] = None
    risk_explanation: str = ""
    key_observations: List[FinancialObservation] = Field(default_factory=list)
    confidence: Optional[str] = None


class FraudFindingInput(_Loose):
    title: str = ""
    category: Optional[str] = None
    severity: Optional[str] = None
    explanation: str = ""


class FraudCheckInput(_Loose):
    summary: str = ""
    suspicion_level: Optional[str] = None
    suspicion_explanation: str = ""
    findings: List[FraudFindingInput] = Field(default_factory=list)


class FraudInvestigationInput(_Loose):
    outcome: Optional[str] = None  # concerns_confirmed | likely_benign | inconclusive
    summary: str = ""
    outcome_explanation: str = ""


class Upstream(_Loose):
    financial_analysis: Optional[FinancialAnalysisInput] = None  # Financial Analysis Agent insights
    fraud_check: Optional[FraudCheckInput] = None                # Fraud Detection Agent assessment
    fraud_investigation: Optional[FraudInvestigationInput] = None  # only when the fraud check found something
    ml_credit_score: Optional[float] = None                      # Random Forest credit score (300-900 scale)
    unavailable: Dict[str, str] = Field(default_factory=dict)    # component -> why it is missing


class CreditRiskProfile(_Loose):
    platform: Optional[str] = None
    submission: Submission
    history: List[Submission] = Field(default_factory=list)  # earlier submissions, most recent first
    upstream: Upstream = Field(default_factory=Upstream)


# ---------------------------------------------------------------- metrics


class CreditMetrics(FinancialMetrics):
    """Financial Analysis figures plus repayment-capacity and stability figures."""
    emi_headroom: Optional[float]                # extra monthly EMI before obligations reach the benchmark share of income
    stressed_disposable_income: Optional[float]  # income minus dues if income fell by the stress percentage
    income_history_points: int                   # submissions with an income figure, including this one
    income_mean: Optional[float]
    income_variation: Optional[float]            # coefficient of variation across submissions
    income_change_since_first: Optional[float]   # current vs earliest submitted income
    history_span_days: Optional[int]


# ---------------------------------------------------------------- LLM output


class RiskFactor(BaseModel):
    factor: str = Field(description="Short name of the factor")
    explanation: str = Field(description="How it affects the chance of repaying, citing figures")
    effect: Effect
    weight: Weight = Field(description="How much it matters to the overall risk")
    evidence: List[str] = Field(description=(
        "Figures and component outputs this rests on: metric names (e.g. 'emi_headroom', "
        "'income_variation') and/or 'financial_analysis.risk_level', 'financial_analysis.key_observations[i]', "
        "'fraud_check.suspicion_level', 'fraud_check.findings[i]', 'ml_credit_score'"))


class CreditRiskAssessment(BaseModel):
    summary: str = Field(description="Three or four sentence overview of the applicant's credit risk for the admin")
    risk_level: RiskLevel
    risk_explanation: str = Field(description="Why this risk level, naming the deciding factors")
    suggested_action: SuggestedAction = Field(description="Advisory next step for the admin, who makes the decision")
    action_explanation: str
    repayment_capacity: SectionAssessment
    income_stability: SectionAssessment
    obligations: SectionAssessment
    repayment_behaviour: SectionAssessment
    risk_factors: List[RiskFactor] = Field(description="The factors that drive the risk level, most important first")
    conditions: List[str] = Field(description="Conditions or checks before extending credit; empty if none are needed")
    use_of_other_assessments: str = Field(description=(
        "How the financial analysis, fraud check and model credit score informed this assessment, "
        "and where and why this assessment disagrees with them"))
    data_limitations: List[str] = Field(description="Missing data or components and how they limit this assessment")
    confidence: Confidence
