"""Exact financial figures and data-quality checks.

These are facts, not judgments: the LLM decides what they mean. Any figure
whose inputs are missing is None, never a guessed or zero value.
"""
from typing import List, Optional

from ..errors import InsufficientData
from .schemas import DataQuality, FinancialMetrics, FinancialProfile

WEEKS_PER_MONTH = 52 / 12


def _ratio(numerator: Optional[float], denominator: Optional[float], digits: int = 4) -> Optional[float]:
    if numerator is None or denominator is None or denominator <= 0:
        return None
    return round(numerator / denominator, digits)


def check_sufficient(profile: FinancialProfile) -> None:
    """Refuse to analyse (and spend an LLM call on) a profile with no financial data."""
    if profile.monthly_income is None and not profile.dues:
        raise InsufficientData("Not enough financial data to analyse: monthly income and dues are both missing")


def compute_metrics(profile: FinancialProfile) -> FinancialMetrics:
    income = profile.monthly_income
    dues = profile.dues
    reported = dues is not None
    dues = dues or []

    amounts = [d.amount for d in dues if d.amount is not None]
    total = round(sum(amounts), 2) if reported else None
    known_status = [d for d in dues if d.is_late is not None]
    late = [d for d in known_status if d.is_late]
    late_days = [d.days_late for d in late if d.days_late is not None]
    hours = profile.weekly_hours

    return FinancialMetrics(
        monthly_income=income,
        total_monthly_dues=total,
        disposable_income=round(income - total, 2) if income is not None and total is not None else None,
        debt_to_income=_ratio(total, income),
        due_count=len(dues) if reported else None,
        late_payment_count=len(late) if known_status else (0 if reported and not dues else None),
        late_payment_ratio=_ratio(len(late), len(known_status)) if known_status else None,
        late_amount_share=_ratio(sum(d.amount for d in late if d.amount is not None), total) if known_status else None,
        average_days_late=round(sum(late_days) / len(late_days), 1) if late_days else None,
        max_days_late=max(late_days) if late_days else (0 if known_status and not late else None),
        largest_due_share=_ratio(max(amounts), total) if amounts else None,
        effective_hourly_income=_ratio(income, hours * WEEKS_PER_MONTH if hours else None, 2),
        employment_duration_years=profile.employment_duration_years,
        weekly_hours=hours,
        platform_rating=profile.platform_rating,
    )


FIELD_LABELS = {
    "monthly_income": "Monthly income",
    "dues": "Monthly dues",
    "employment_duration_years": "Time with current platform",
    "weekly_hours": "Weekly work hours",
    "platform_rating": "Platform rating",
    "platform": "Platform name",
}


def assess_data_quality(profile: FinancialProfile) -> DataQuality:
    missing = [f for f in FIELD_LABELS if getattr(profile, f) in (None, "")]
    gaps: List[str] = [f"{FIELD_LABELS[f]} was not provided." for f in missing]
    # CredChain records dues/obligations but not day-to-day living expenses.
    gaps.append("Living expenses (food, transport, utilities not listed as dues) are not collected, "
                "so disposable income overstates what is really left each month.")

    dues = profile.dues or []
    if profile.dues == []:
        gaps.append("No dues were reported, so there is no payment history to assess.")
    if any(d.amount is None for d in dues):
        gaps.append("Some dues have no amount, so total dues may be understated.")
    if any(d.is_late is None for d in dues):
        gaps.append("Some dues have no on-time/late status.")
    if any(d.is_late and d.days_late is None for d in dues):
        gaps.append("Some late dues do not say how many days late they were.")
    if any(d.due_date is None for d in dues):
        gaps.append("Some dues have no due date.")
    if profile.monthly_income is not None and profile.monthly_income <= 0:
        gaps.append("Monthly income is zero or negative.")
    if profile.verification_status != "accepted":
        gaps.append("These details have not been verified by an admin yet.")

    serious = len(missing) + (profile.dues == [])
    completeness = "high" if serious == 0 else "medium" if serious <= 2 else "low"
    return DataQuality(missing_fields=missing, gaps=gaps, completeness=completeness)
