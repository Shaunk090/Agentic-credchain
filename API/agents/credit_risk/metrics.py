"""Exact repayment-capacity and income-stability figures for the Credit Risk
Assessment Agent. These are facts for the LLM to interpret; unknown inputs
give None, never a guessed or zero value."""
import re
import statistics
from typing import List, Optional

from ..errors import InsufficientData
from ..financial_analysis.metrics import compute_metrics as compute_financial_metrics
from ..financial_analysis.schemas import FinancialProfile
from .schemas import CreditMetrics, CreditRiskProfile

# Indian lenders commonly cap fixed obligations (FOIR) at about half of income.
OBLIGATION_BENCHMARK = 0.5
STRESS_INCOME_DROP = 0.2  # gig income can fall this much in a slow month


def check_sufficient(profile: CreditRiskProfile) -> None:
    s = profile.submission
    if s.monthly_income is None and not s.dues:
        raise InsufficientData("Not enough data to assess credit risk: monthly income and dues are both missing")


def compute_metrics(profile: CreditRiskProfile) -> CreditMetrics:
    s = profile.submission
    base = compute_financial_metrics(FinancialProfile(
        platform=profile.platform, monthly_income=s.monthly_income,
        employment_duration_years=s.employment_duration_years, weekly_hours=s.weekly_hours,
        platform_rating=s.platform_rating, dues=s.dues, verification_status=s.verification_status,
    ))
    income, dues = base.monthly_income, base.total_monthly_dues

    emi_headroom = stressed = None
    if income is not None and income > 0 and dues is not None:
        emi_headroom = round(max(0.0, OBLIGATION_BENCHMARK * income - dues), 2)
        stressed = round(income * (1 - STRESS_INCOME_DROP) - dues, 2)

    # Income across submissions, oldest first, ending with this one.
    points = [h for h in reversed(profile.history) if h.monthly_income is not None]
    if s.monthly_income is not None:
        points.append(s)
    incomes = [p.monthly_income for p in points]
    mean = round(statistics.fmean(incomes), 2) if incomes else None
    variation = (round(statistics.pstdev(incomes) / mean, 4)
                 if len(incomes) >= 2 and mean and mean > 0 else None)
    change = (round((incomes[-1] - incomes[0]) / incomes[0], 4)
              if len(incomes) >= 2 and incomes[0] and incomes[0] > 0 else None)
    span = ((points[-1].submitted_at - points[0].submitted_at).days
            if len(points) >= 2 and points[0].submitted_at and points[-1].submitted_at else None)

    return CreditMetrics(
        **base.model_dump(),
        emi_headroom=emi_headroom,
        stressed_disposable_income=stressed,
        income_history_points=len(incomes),
        income_mean=mean,
        income_variation=variation,
        income_change_since_first=change,
        history_span_days=span,
    )


def known_limitations(profile: CreditRiskProfile) -> List[str]:
    u = profile.upstream
    notes = ["Living expenses are not collected, so real repayment capacity is lower than the figures suggest."]
    names = {"financial_analysis": "financial analysis", "fraud_check": "fraud check", "ml_credit_score": "model credit score"}
    for key, label in names.items():
        if getattr(u, key) is None:
            reason = u.unavailable.get(key)
            notes.append(f"The {label} was not available" + (f" ({reason})" if reason else "") + ".")
    if len([h for h in profile.history if h.monthly_income is not None]) == 0:
        notes.append("No earlier submissions, so income stability over time cannot be measured.")
    if profile.submission.verification_status != "accepted":
        notes.append("These details have not been verified by an admin yet.")
    return notes


# ---------------------------------------------------------------- evidence references

_UPSTREAM = re.compile(r"^(financial_analysis|fraud_check|fraud_investigation)\.([a-z_]+)(?:\[(\d+)\])?$")


def resolve_ref(profile: CreditRiskProfile, metrics: CreditMetrics, ref: str) -> bool:
    """True if `ref` names an available metric or a part of an upstream output."""
    ref = ref.strip()
    if ref in CreditMetrics.model_fields:
        return getattr(metrics, ref) is not None
    # Facts from the submission itself are valid evidence too: bare names such
    # as "verification_status", or paths such as "submission.dues[0].amount".
    from ..fraud_detection.checks import resolve_path
    from ..fraud_detection.schemas import FraudProfile
    fp = FraudProfile(platform=profile.platform, submission=profile.submission, history=profile.history)
    if ref in profile.submission.model_fields:
        return getattr(profile.submission, ref) not in (None, [], "")
    if ref.startswith(("submission", "history", "platform")) and resolve_path(fp, ref):
        return True
    if ref == "ml_credit_score":
        return profile.upstream.ml_credit_score is not None
    m = _UPSTREAM.match(ref)
    if not m:
        return False
    source = getattr(profile.upstream, m.group(1))
    if source is None or m.group(2) not in type(source).model_fields:
        return False
    value = getattr(source, m.group(2))
    if m.group(3) is None:
        return value not in (None, "", [])
    return isinstance(value, list) and int(m.group(3)) < len(value)
