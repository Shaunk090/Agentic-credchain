"""Automated consistency checks for the Fraud Detection Agent.

Each check reports a fact ("a due is marked 30 days late but its due date is
only 10 days before submission"), never a verdict. The LLM weighs every flag,
clearing the ones with an innocent explanation. Thresholds are named so they
are easy to review.
"""
import re
from collections import defaultdict
from datetime import date
from typing import Any, List, Optional

from ..errors import InsufficientData
from .schemas import Flag, FraudProfile, Submission

WEEKS_PER_MONTH = 52 / 12
DAYS_LATE_TOLERANCE = 3        # allow small differences in how days late are counted
STALE_DUE_DAYS = 365           # a "monthly due" dated over a year before submission
FUTURE_DUE_DAYS = 90           # a due dated more than this after submission
MAX_PLAUSIBLE_HOURLY = 1000    # INR per hour; gig earnings are normally far below this
MAX_WEEKLY_HOURS = 84          # 12 hours a day, 7 days a week
ROUND_AMOUNT = 1000            # every figure a multiple of this
MIN_ROUND_VALUES = 3
TENURE_TOLERANCE_YEARS = 0.25
SHORT_INTERVAL_DAYS = 90
INCOME_CHANGE = 0.5            # 50% change between submissions
RATING_CHANGE = 1.0            # stars
RAPID_WINDOW_DAYS = 30
RAPID_SUBMISSIONS = 3          # this many submissions inside the window

REQUIRED_DOCUMENTS = ["dueCertificates", "ratingsImage", "joiningCertificate", "weeklyWorkHoursPdf", "bankStatement"]


def check_sufficient(profile: FraudProfile) -> None:
    s = profile.submission
    if s.monthly_income is None and not s.dues and s.weekly_hours is None and s.employment_duration_years is None:
        raise InsufficientData("Not enough data to check: the submission has no income, dues, hours or tenure")


def _key(text: Optional[str]) -> str:
    return (text or "").strip().lower()


def _late_count(s: Submission) -> int:
    return sum(1 for d in s.dues or [] if d.is_late)


def _total(s: Submission) -> float:
    return sum(d.amount for d in s.dues or [] if d.amount is not None)


# ---------------------------------------------------------------- current submission


def _due_checks(s: Submission) -> List[Flag]:
    flags: List[Flag] = []
    when = s.submitted_at
    for i, d in enumerate(s.dues or []):
        ref = f"submission.dues[{i}]"
        name = d.title or f"due #{i + 1}"
        if d.is_late is False and (d.days_late or 0) > 0:
            flags.append(Flag(id=f"on_time_with_days_late:dues[{i}]", category="inconsistency",
                              detail=f"'{name}' is marked on time but has {d.days_late} days late recorded.",
                              fields=[f"{ref}.is_late", f"{ref}.days_late"]))
        if when is None or d.due_date is None:
            continue
        gap = (when - d.due_date).days  # days between due date and submission
        if d.is_late and gap < 0:
            flags.append(Flag(id=f"late_before_due:dues[{i}]", category="inconsistency",
                              detail=f"'{name}' is marked late, but its due date {d.due_date} is after the submission date {when}.",
                              fields=[f"{ref}.is_late", f"{ref}.due_date", "submission.submitted_at"]))
        elif d.is_late and d.days_late is not None and d.days_late > gap + DAYS_LATE_TOLERANCE:
            flags.append(Flag(id=f"days_late_exceeds_elapsed:dues[{i}]", category="inconsistency",
                              detail=f"'{name}' is recorded as {d.days_late} days late, but only {gap} days passed "
                                     f"between its due date {d.due_date} and the submission on {when}.",
                              fields=[f"{ref}.days_late", f"{ref}.due_date", "submission.submitted_at"]))
        if gap > STALE_DUE_DAYS:
            flags.append(Flag(id=f"stale_due_date:dues[{i}]", category="unusual_payment_pattern",
                              detail=f"'{name}' is listed as a monthly due but is dated {d.due_date}, {gap} days before submission.",
                              fields=[f"{ref}.due_date", "submission.submitted_at"]))
        elif -gap > FUTURE_DUE_DAYS:
            flags.append(Flag(id=f"far_future_due_date:dues[{i}]", category="unusual_payment_pattern",
                              detail=f"'{name}' is dated {d.due_date}, {-gap} days after submission.",
                              fields=[f"{ref}.due_date", "submission.submitted_at"]))

    groups = defaultdict(list)
    for i, d in enumerate(s.dues or []):
        if d.amount is not None:
            groups[(_key(d.organization) or _key(d.title), d.amount)].append(i)
    for (who, amount), idx in groups.items():
        if len(idx) > 1:
            flags.append(Flag(id="duplicate_dues:" + ",".join(f"dues[{i}]" for i in idx), category="unusual_payment_pattern",
                              detail=f"{len(idx)} dues to '{who}' have the same amount INR {amount:,.0f} "
                                     f"(dues {', '.join(str(i + 1) for i in idx)}).",
                              fields=[f"submission.dues[{i}]" for i in idx]))
    return flags


def _value_checks(s: Submission) -> List[Flag]:
    flags: List[Flag] = []
    income, hours = s.monthly_income, s.weekly_hours
    if income and income > 0 and hours is not None:
        if hours == 0:
            flags.append(Flag(id="income_without_hours", category="implausible_value",
                              detail=f"Reports INR {income:,.0f} a month from gig work but 0 weekly hours.",
                              fields=["submission.monthly_income", "submission.weekly_hours"]))
        else:
            hourly = income / (hours * WEEKS_PER_MONTH)
            if hourly > MAX_PLAUSIBLE_HOURLY:
                flags.append(Flag(id="implausible_hourly_income", category="implausible_value",
                                  detail=f"Income works out to INR {hourly:,.0f} per hour "
                                         f"(INR {income:,.0f} a month over {hours:g} hours a week).",
                                  fields=["submission.monthly_income", "submission.weekly_hours"]))
    if hours is not None and hours > MAX_WEEKLY_HOURS:
        flags.append(Flag(id="excessive_hours", category="implausible_value",
                          detail=f"Reports {hours:g} hours a week (more than {MAX_WEEKLY_HOURS}).",
                          fields=["submission.weekly_hours"]))
    total = _total(s)
    if income is not None and total > 0 and (income <= 0 or total > income):
        flags.append(Flag(id="dues_exceed_income", category="inconsistency",
                          detail=f"Monthly dues of INR {total:,.0f} exceed monthly income of INR {income:,.0f}.",
                          fields=["submission.monthly_income", "submission.dues"]))
    values = [v for v in [income] + [d.amount for d in s.dues or []] if v]
    if len(values) >= MIN_ROUND_VALUES and all(v % ROUND_AMOUNT == 0 for v in values):
        flags.append(Flag(id="all_round_amounts", category="implausible_value",
                          detail=f"Income and every due amount are exact multiples of INR {ROUND_AMOUNT:,} ({len(values)} values).",
                          fields=["submission.monthly_income", "submission.dues"]))
    if s.documents_provided is not None:
        missing = [d for d in REQUIRED_DOCUMENTS if d not in s.documents_provided]
        if missing:
            flags.append(Flag(id="missing_documents", category="missing_record",
                              detail=f"Required proof documents not uploaded: {', '.join(missing)}.",
                              fields=["submission.documents_provided"]))
    return flags


# ---------------------------------------------------------------- history


def _history_checks(profile: FraudProfile) -> List[Flag]:
    flags: List[Flag] = []
    cur = profile.submission
    if not profile.history:
        return flags
    prev = profile.history[0]
    elapsed = (cur.submitted_at - prev.submitted_at).days if cur.submitted_at and prev.submitted_at else None
    recent = elapsed is not None and elapsed <= SHORT_INTERVAL_DAYS
    since = f" {elapsed} days after" if elapsed is not None else " after"

    if cur.employment_duration_years is not None and prev.employment_duration_years is not None:
        change = cur.employment_duration_years - prev.employment_duration_years
        fields = ["submission.employment_duration_years", "history[0].employment_duration_years"]
        if change < -TENURE_TOLERANCE_YEARS:
            flags.append(Flag(id="tenure_decreased", category="history_change",
                              detail=f"Time with platform went down from {prev.employment_duration_years:g} to "
                                     f"{cur.employment_duration_years:g} years since the previous submission.", fields=fields))
        elif elapsed is not None and change > elapsed / 365 + TENURE_TOLERANCE_YEARS:
            flags.append(Flag(id="tenure_grew_too_fast", category="history_change",
                              detail=f"Time with platform rose by {change:g} years, but only {elapsed} days passed "
                                     "since the previous submission.", fields=fields))

    if recent and cur.monthly_income is not None and prev.monthly_income and prev.monthly_income > 0:
        change = (cur.monthly_income - prev.monthly_income) / prev.monthly_income
        if abs(change) > INCOME_CHANGE:
            flags.append(Flag(id="income_changed_sharply", category="history_change",
                              detail=f"Monthly income changed {change:+.0%} (INR {prev.monthly_income:,.0f} to "
                                     f"INR {cur.monthly_income:,.0f}){since} the previous submission.",
                              fields=["submission.monthly_income", "history[0].monthly_income"]))

    if recent and cur.platform_rating is not None and prev.platform_rating is not None \
            and abs(cur.platform_rating - prev.platform_rating) >= RATING_CHANGE:
        flags.append(Flag(id="rating_changed_sharply", category="history_change",
                          detail=f"Platform rating changed from {prev.platform_rating:g} to {cur.platform_rating:g}"
                                 f"{since} the previous submission.",
                          fields=["submission.platform_rating", "history[0].platform_rating"]))

    # Same due (title, organisation and due date) whose late record changed.
    prev_dues = {(_key(d.title), _key(d.organization), d.due_date): (i, d) for i, d in enumerate(prev.dues or [])}
    cur_keys = set()
    for i, d in enumerate(cur.dues or []):
        k = (_key(d.title), _key(d.organization), d.due_date)
        cur_keys.add(k)
        if k in prev_dues:
            j, p = prev_dues[k]
            if p.is_late and (d.is_late is False or (d.days_late or 0) < (p.days_late or 0)):
                flags.append(Flag(id=f"late_record_changed:dues[{i}]", category="history_change",
                                  detail=f"'{d.title}' due {d.due_date} was {p.days_late} days late in the previous "
                                         f"submission but is now {'on time' if d.is_late is False else f'{d.days_late} days late'}.",
                                  fields=[f"submission.dues[{i}].is_late", f"submission.dues[{i}].days_late",
                                          f"history[0].dues[{j}].is_late", f"history[0].dues[{j}].days_late"]))
    # Previously-late dues that vanished (a paid-off loan is a possible innocent reason; the LLM weighs it).
    late_removed = [(j, p) for k, (j, p) in prev_dues.items() if k not in cur_keys and p.is_late]
    if late_removed:
        flags.append(Flag(id="late_dues_dropped", category="history_change",
                          detail=f"{len(late_removed)} due(s) that were late in the previous submission no longer appear: "
                                 + ", ".join(f"'{p.title}'" for _, p in late_removed) + ".",
                          fields=[f"history[0].dues[{j}]" for j, _ in late_removed]))

    if prev.verification_status == "rejected":
        improved = [label for label, better in [
            ("income up", (cur.monthly_income or 0) > (prev.monthly_income or 0)),
            ("fewer late payments", _late_count(cur) < _late_count(prev)),
            ("rating up", (cur.platform_rating or 0) > (prev.platform_rating or 0)),
            ("lower total dues", _total(cur) < _total(prev)),
        ] if better]
        if len(improved) >= 2:
            flags.append(Flag(id="improved_after_rejection", category="history_change",
                              detail=f"Resubmitted{since} a rejected submission with better figures: {', '.join(improved)}.",
                              fields=["history[0].verification_status", "submission.monthly_income",
                                      "submission.platform_rating", "submission.dues"]))

    if cur.submitted_at:
        within = [h for h in profile.history if h.submitted_at and (cur.submitted_at - h.submitted_at).days <= RAPID_WINDOW_DAYS]
        if len(within) + 1 >= RAPID_SUBMISSIONS:
            flags.append(Flag(id="rapid_resubmissions", category="history_change",
                              detail=f"{len(within) + 1} submissions within {RAPID_WINDOW_DAYS} days.",
                              fields=["history"]))
    return flags


def run_checks(profile: FraudProfile) -> List[Flag]:
    s = profile.submission
    return _due_checks(s) + _value_checks(s) + _history_checks(profile)


def known_limitations(profile: FraudProfile) -> List[str]:
    notes = ["Uploaded documents are not read by this agent, so figures cannot be checked against them."]
    if profile.submission.submitted_at is None:
        notes.append("The submission date is unknown, so due dates and days late could not be checked.")
    if not profile.history:
        notes.append("No earlier submissions from this applicant, so changes over time could not be checked.")
    if profile.submission.documents_provided is None:
        notes.append("It is not known which documents were uploaded.")
    return notes


# ---------------------------------------------------------------- evidence references

_PATH = re.compile(r"^(platform|submission|history(?:\[(\d+)\])?)((?:\.[a-z_]+(?:\[\d+\])?)*)$")
_STEP = re.compile(r"\.([a-z_]+)(?:\[(\d+)\])?")


def resolve_path(profile: FraudProfile, path: str) -> bool:
    """True if `path` (e.g. 'history[0].dues[2].days_late') names a real field."""
    m = _PATH.match(path.strip())
    if not m:
        return False
    data: Any = profile.model_dump()
    if m.group(1) == "platform":
        return m.group(3) == ""
    if m.group(1) == "history":  # the whole history, no index
        return m.group(3) == "" and bool(data["history"])
    if m.group(2) is not None:
        idx = int(m.group(2))
        if idx >= len(data["history"]):
            return False
        node = data["history"][idx]
    else:
        node = data["submission"]
    for name, index in _STEP.findall(m.group(3)):
        if not isinstance(node, dict) or name not in node:
            return False
        node = node[name]
        if index != "":
            if not isinstance(node, list) or int(index) >= len(node):
                return False
            node = node[int(index)]
    return True
