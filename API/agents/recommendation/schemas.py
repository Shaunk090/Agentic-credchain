"""Input and output models for the Recommendation Agent, which combines the
other components' outputs into the final credit assessment report.

The Random Forest credit score is passed through untouched: the LLM output
has no score field, and the agent rejects text that quotes any other score.
"""
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from ..financial_analysis.schemas import Confidence, Priority

Source = Literal["financial_analysis", "fraud_check", "fraud_investigation", "credit_risk", "ml_credit_score", "routing"]
Recommendation = Literal["approve", "approve_with_conditions", "refer_for_human_review", "decline"]
Level = Literal["low", "medium", "high"]


class _Loose(BaseModel):
    model_config = ConfigDict(extra="ignore")


class ModelScore(_Loose):
    value: float
    scale: str = "300-900"
    band: str  # as on the applicant's score page: Excellent / Good / Fair / Needs Improvement


class RoutingInput(_Loose):
    required: bool
    status: str          # awaiting_human_review | ready_for_decision
    priority: str
    reasons: List[str] = Field(default_factory=list)


class RecommendationInput(_Loose):
    """Everything the other components produced. Any component may be missing."""
    platform: Optional[str] = None
    key_figures: Dict[str, Any] = Field(default_factory=dict)  # exact figures computed in code
    financial_analysis: Optional[Dict[str, Any]] = None        # Financial Analysis Agent insights
    fraud_check: Optional[Dict[str, Any]] = None               # Fraud Detection Agent assessment
    fraud_investigation: Optional[Dict[str, Any]] = None       # Fraud Investigation Agent report
    credit_risk: Optional[Dict[str, Any]] = None               # Credit Risk Assessment Agent assessment
    ml_credit_score: Optional[ModelScore] = None               # Random Forest prediction
    routing: RoutingInput                                       # where the workflow sent the application
    unavailable: Dict[str, str] = Field(default_factory=dict)  # component -> why it is missing


# ---------------------------------------------------------------- LLM output


class Point(BaseModel):
    title: str = Field(description="Short headline")
    explanation: str = Field(description="One or two sentences citing the figures or findings behind it")
    sources: List[Source] = Field(description="Which components this comes from")


class Risk(BaseModel):
    title: str
    explanation: str = Field(description="What could go wrong and why, citing the evidence")
    likelihood: Level
    impact: Level
    mitigation: str = Field(description="How the lender could reduce this risk")
    sources: List[Source]


class Action(BaseModel):
    action: str
    rationale: str
    priority: Priority


class CreditAssessmentReport(BaseModel):
    """The final report. Deliberately has no credit score field: the model's
    score is attached by code, never written by the LLM."""
    executive_summary: str = Field(description="Four to six sentence overview for the admin")
    overall_recommendation: Recommendation
    recommendation_explanation: str = Field(description="Why, naming the deciding factors and any conditions")
    strengths: List[Point] = Field(description="The applicant's financial strengths, most important first")
    weaknesses: List[Point] = Field(description="The applicant's financial weaknesses, most important first")
    risks: List[Risk] = Field(description="Risks to repayment or to the accuracy of the application")
    recommendations_for_lender: List[Action] = Field(description="Conditions, checks or terms for the admin")
    recommendations_for_applicant: List[Action] = Field(description="Steps that would improve the applicant's position")
    agreement_between_assessments: str = Field(description="Where the components agree and where they disagree, and how that was resolved")
    data_limitations: List[str]
    confidence: Confidence
