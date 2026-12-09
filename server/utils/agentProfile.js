// Builds the input for the Financial Analysis Agent (API/agents/financial_analysis).
// Only financial fields are sent: no name, Aadhaar, PAN, email, phone or address
// leaves the CredChain server.
//
// Missing values are sent as null, never 0: the agent must be able to tell
// "earns nothing" apart from "income not provided".

const num = (v) => (v === null || v === undefined || v === '' || !Number.isFinite(Number(v)) ? null : Number(v));

function buildFinancialProfile(detail, platform) {
  return {
    platform: platform || null,
    monthly_income: num(detail.monthlyIncome),
    employment_duration_years: num(detail.duration),
    weekly_hours: num(detail.hours),
    platform_rating: num(detail.rating),
    verification_status: detail.verified || 'pending',
    dues: Array.isArray(detail.dues)
      ? detail.dues.map(due => ({
          title: due.title || null,
          organization: due.organization || null,
          amount: num(due.amount),
          due_date: due.dueDate && !isNaN(new Date(due.dueDate)) ? new Date(due.dueDate).toISOString().slice(0, 10) : null,
          is_late: typeof due.isLate === 'boolean' ? due.isLate : null,
          days_late: due.isLate ? num(due.daysLate) : (due.isLate === false ? 0 : null),
        }))
      : null,
  };
}

const isoDate = (d) => (d && !isNaN(new Date(d)) ? new Date(d).toISOString().slice(0, 10) : null);

// One submission for the Fraud Detection Agent: the same financial fields,
// plus when it was submitted, its review status and which document types were
// uploaded (never the document links or the admin's remarks).
function toSubmission(detail) {
  const { platform, ...financial } = buildFinancialProfile(detail, null);
  return {
    ...financial,
    submitted_at: isoDate(detail.dateToday),
    documents_provided: detail.documents
      ? Object.keys(detail.documents).filter(k => detail.documents[k])
      : null,
  };
}

// Input for the Fraud Detection Agent (API/agents/fraud_detection): the
// submission under review plus the applicant's earlier submissions, most
// recent first. No identity data.
function buildFraudProfile(detail, platform, history = []) {
  return {
    platform: platform || null,
    submission: toSubmission(detail),
    history: history.map(toSubmission),
  };
}

// Input for the credit-assessment workflow (API/workflows/credit_assessment):
// the applicant's submission and earlier submissions, earlier agent outputs to
// reuse (`cached`, keyed by step) and the steps to regenerate (`refresh`).
function buildWorkflowInput(detail, platform, history = [], cached = {}, refresh = []) {
  return { ...buildFraudProfile(detail, platform, history), cached, refresh };
}

module.exports = { buildFinancialProfile, buildFraudProfile, buildWorkflowInput };
