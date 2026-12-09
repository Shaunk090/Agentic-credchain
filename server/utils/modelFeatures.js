// Builds the input for the credit-score model (API/app.py) from a user's
// verified financial details. The keys and scales here must match the
// columns in API/data/training_data.csv.

const round = (n, digits = 4) => Number(n.toFixed(digits));

function buildModelFeatures(detail, platform) {
  const dues = Array.isArray(detail.dues) ? detail.dues : [];
  const income = Number(detail.monthlyIncome) || 0;
  const totalDues = dues.reduce((sum, due) => sum + (Number(due.amount) || 0), 0);
  const lateCount = dues.filter(due => due.isLate).length;

  return {
    platform: platform || '',
    income,
    dues: totalDues,
    // Share of reported dues that were paid late (0-1).
    default_rate: dues.length > 0 ? round(lateCount / dues.length) : 0,
    // Training data uses dues / income, and the dues amount itself when
    // income is zero or negative.
    cost_to_income: income > 0 ? round(totalDues / income) : totalDues,
    // App collects 1-5 stars; training data rates platforms on 0-10.
    platform_rating: (Number(detail.rating) || 0) * 2,
    work_hours_per_week: Number(detail.hours) || 0,
  };
}

module.exports = { buildModelFeatures };
