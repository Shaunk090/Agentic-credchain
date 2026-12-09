import { useCallback, useEffect, useState } from 'react';
import axios from 'axios';

// Admin view of the AI credit-assessment workflow for one submission:
// which agents ran and how, why the workflow routed the way it did, each
// agent's findings, the final report and whether human review is required.

const AGENTS = [
  { key: 'financial_analysis', label: 'Financial Analysis', icon: '💰', role: 'Income, dues, payment history and employment' },
  { key: 'fraud_check', label: 'Fraud Detection', icon: '🔎', role: 'Inconsistencies, unusual payment patterns, suspicious records' },
  { key: 'ml_score', label: 'Credit Score Model', icon: '📈', role: 'Random Forest prediction (machine learning, not AI-written)' },
  { key: 'fraud_investigation', label: 'Fraud Investigation', icon: '🕵️', role: 'Closer look, only when fraud detection finds something' },
  { key: 'credit_risk', label: 'Credit Risk Assessment', icon: '⚖️', role: 'Repayment capacity, income stability, obligations' },
  { key: 'recommendation', label: 'Recommendation', icon: '📝', role: 'Combines everything into the final report' },
];

const DECISIONS = {
  triage: 'Triage after initial checks',
  post_investigation: 'After the fraud investigation',
  uncertainty_check: 'Certainty check',
};

const ROUTES = {
  credit_risk: 'Credit risk assessment',
  fraud_investigation: 'Fraud investigation',
  human_review: 'Human review',
  decision_ready: 'Ready for decision',
};

const RECOMMENDATIONS = {
  approve: { label: 'Approve', cls: 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40' },
  approve_with_conditions: { label: 'Approve with conditions', cls: 'bg-sky-500/20 text-sky-300 border-sky-500/40' },
  refer_for_human_review: { label: 'Refer for human review', cls: 'bg-amber-500/20 text-amber-300 border-amber-500/40' },
  decline: { label: 'Decline', cls: 'bg-red-500/20 text-red-300 border-red-500/40' },
};

const LEVEL_CLS = {
  none: 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40',
  low: 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40',
  moderate: 'bg-amber-500/20 text-amber-300 border-amber-500/40',
  medium: 'bg-amber-500/20 text-amber-300 border-amber-500/40',
  high: 'bg-red-500/20 text-red-300 border-red-500/40',
  very_high: 'bg-red-500/30 text-red-200 border-red-500/60',
};

const pretty = (s) => (s ? String(s).replace(/_/g, ' ') : '—');
const pct = (v) => (v === null || v === undefined ? '—' : `${Math.round(v * 100)}%`);
const inr = (v) => (v === null || v === undefined ? '—' : `₹${Number(v).toLocaleString('en-IN')}`);

function Chip({ children, cls = 'bg-white/10 text-[#b8cfff] border-white/20' }) {
  return <span className={`inline-block px-2.5 py-0.5 rounded-full text-[11px] font-bold uppercase tracking-wider border ${cls}`}>{children}</span>;
}

function stepView(step) {
  if (!step) return { label: 'Not reached', cls: 'bg-white/5 text-gray-400 border-white/10', dot: 'bg-gray-500' };
  if (step.status === 'generated') return { label: 'Completed', cls: 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40', dot: 'bg-emerald-400' };
  if (step.status === 'reused') return { label: 'Completed (cached)', cls: 'bg-sky-500/20 text-sky-300 border-sky-500/40', dot: 'bg-sky-400' };
  if (step.status === 'skipped' && !step.error) return { label: 'Not needed', cls: 'bg-white/10 text-gray-300 border-white/20', dot: 'bg-gray-400' };
  return { label: step.status === 'failed' ? 'Failed' : 'Unavailable', cls: 'bg-red-500/20 text-red-300 border-red-500/40', dot: 'bg-red-400' };
}

function Section({ title, icon, children, defaultOpen = true }) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <div className="rounded-2xl border border-white/10 bg-white/5">
      <button onClick={() => setOpen(!open)} className="w-full flex justify-between items-center px-4 py-3 text-left">
        <span className="font-bold text-white flex items-center gap-2"><span>{icon}</span>{title}</span>
        <span className="text-[#b8cfff] text-xs">{open ? 'Hide ▲' : 'Show ▼'}</span>
      </button>
      {open && <div className="px-4 pb-4 space-y-3 text-sm text-[#d6e2ff]">{children}</div>}
    </div>
  );
}

function List({ items, empty = 'None.', render }) {
  if (!items || items.length === 0) return <p className="text-gray-400 italic text-xs">{empty}</p>;
  return <ul className="space-y-2">{items.map((it, i) => <li key={i}>{render(it, i)}</li>)}</ul>;
}

// ---------------------------------------------------------------- sections

function OutcomeBanner({ report }) {
  const review = report.review;
  if (review.required) {
    return (
      <div className="rounded-2xl border border-amber-500/40 bg-amber-500/10 p-4 space-y-2">
        <div className="flex flex-wrap items-center gap-3">
          <span className="text-2xl">🧑‍⚖️</span>
          <span className="text-lg font-extrabold text-amber-200">Human review required</span>
          <Chip cls={LEVEL_CLS[review.priority] || undefined}>{review.priority} priority</Chip>
        </div>
        <ul className="list-disc list-inside text-sm text-amber-100/90 space-y-1">
          {review.reasons.map((r, i) => <li key={i}>{r}</li>)}
        </ul>
      </div>
    );
  }
  return (
    <div className="rounded-2xl border border-emerald-500/40 bg-emerald-500/10 p-4 flex items-center gap-3">
      <span className="text-2xl">✅</span>
      <div>
        <div className="text-lg font-extrabold text-emerald-200">Ready for decision</div>
        <div className="text-sm text-emerald-100/80">No doubts were found by the automated checks. You make the final decision.</div>
      </div>
    </div>
  );
}

function Pipeline({ steps }) {
  return (
    <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
      {AGENTS.map(a => {
        const step = steps[a.key];
        const v = stepView(step);
        const note = step && (step.error ? step.error.message : step.reason);
        return (
          <div key={a.key} className="rounded-2xl border border-white/10 bg-black/20 p-3 space-y-1.5">
            <div className="flex items-center justify-between gap-2">
              <span className="font-bold text-white flex items-center gap-2"><span>{a.icon}</span>{a.label}</span>
              <span className={`w-2.5 h-2.5 rounded-full ${v.dot}`} />
            </div>
            <p className="text-[11px] text-gray-400">{a.role}</p>
            <div className="flex items-center gap-2 flex-wrap">
              <Chip cls={v.cls}>{v.label}</Chip>
              {step && step.status === 'generated' && step.duration_ms > 0 && (
                <span className="text-[11px] text-gray-400">{step.duration_ms < 100 ? '<0.1s' : `${(step.duration_ms / 1000).toFixed(1)}s`}</span>
              )}
            </div>
            {note && <p className="text-[11px] text-gray-300">{note}</p>}
          </div>
        );
      })}
    </div>
  );
}

function RoutingPath({ path }) {
  return (
    <ol className="relative border-l border-[#4f8cfb]/40 ml-2 space-y-3">
      {path.map((d, i) => (
        <li key={i} className="ml-4">
          <span className="absolute -left-1.5 w-3 h-3 rounded-full bg-[#4f8cfb]" />
          <div className="text-white font-semibold">
            {DECISIONS[d.node] || pretty(d.node)} → <span className="text-[#a770ef]">{ROUTES[d.route] || pretty(d.route)}</span>
          </div>
          <ul className="text-xs text-gray-300 list-disc list-inside">{d.reasons.map((r, j) => <li key={j}>{r}</li>)}</ul>
        </li>
      ))}
    </ol>
  );
}

function ModelScore({ overview }) {
  if (overview.model_credit_score === null) return <p className="text-gray-400 text-xs italic">Model score unavailable.</p>;
  return (
    <div className="flex items-center gap-4">
      <div className="text-4xl font-extrabold text-white">{Math.round(overview.model_credit_score)}</div>
      <div>
        <Chip>{overview.model_credit_score_band}</Chip>
        <p className="text-[11px] text-gray-400 mt-1">Random Forest model, 300–900 scale. Calculated by the ML model, never written by the AI agents.</p>
      </div>
    </div>
  );
}

function FinalReport({ rec }) {
  if (!rec) return <p className="text-gray-400 italic text-xs">The final report could not be produced. See the pipeline above.</p>;
  const r = rec.report;
  const recView = RECOMMENDATIONS[r.overall_recommendation] || {};
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <span className="text-xs uppercase tracking-wider text-gray-400 font-bold">AI recommendation</span>
        <Chip cls={recView.cls}>{recView.label || pretty(r.overall_recommendation)}</Chip>
        <Chip>confidence: {r.confidence}</Chip>
      </div>
      <p className="text-white leading-relaxed">{r.executive_summary}</p>
      <p className="text-xs text-gray-300"><span className="font-bold text-white">Why: </span>{r.recommendation_explanation}</p>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
        <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/5 p-3">
          <h5 className="font-bold text-emerald-300 mb-2">Strengths</h5>
          <List items={r.strengths} render={p => <><b className="text-white">{p.title}.</b> {p.explanation}</>} />
        </div>
        <div className="rounded-xl border border-rose-500/30 bg-rose-500/5 p-3">
          <h5 className="font-bold text-rose-300 mb-2">Weaknesses</h5>
          <List items={r.weaknesses} render={p => <><b className="text-white">{p.title}.</b> {p.explanation}</>} />
        </div>
      </div>

      <div>
        <h5 className="font-bold text-white mb-2">Risks</h5>
        <List items={r.risks} render={k => (
          <div className="rounded-xl border border-white/10 bg-black/20 p-3 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <b className="text-white">{k.title}</b>
              <Chip cls={LEVEL_CLS[k.likelihood]}>likelihood {k.likelihood}</Chip>
              <Chip cls={LEVEL_CLS[k.impact]}>impact {k.impact}</Chip>
            </div>
            <p>{k.explanation}</p>
            <p className="text-xs text-sky-200"><b>Mitigation:</b> {k.mitigation}</p>
          </div>
        )} />
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
        <div>
          <h5 className="font-bold text-white mb-2">For the lender</h5>
          <List items={r.recommendations_for_lender} render={a => <><Chip cls={LEVEL_CLS[a.priority]}>{a.priority}</Chip> <b className="text-white">{a.action}</b> <span className="text-gray-300">— {a.rationale}</span></>} />
        </div>
        <div>
          <h5 className="font-bold text-white mb-2">For the applicant</h5>
          <List items={r.recommendations_for_applicant} render={a => <><Chip cls={LEVEL_CLS[a.priority]}>{a.priority}</Chip> <b className="text-white">{a.action}</b> <span className="text-gray-300">— {a.rationale}</span></>} />
        </div>
      </div>

      <p className="text-xs"><b className="text-white">How the assessments compare: </b>{r.agreement_between_assessments}</p>
      {r.data_limitations.length > 0 && (
        <div className="text-xs text-gray-300"><b className="text-white">Limitations: </b>{r.data_limitations.join(' ')}</div>
      )}
      {rec.warnings && rec.warnings.length > 0 && (
        <div className="text-xs text-amber-200 bg-amber-500/10 border border-amber-500/30 rounded-xl p-2">
          ⚠️ {rec.warnings.join(' ')}
        </div>
      )}
    </div>
  );
}

function KeyFigures({ figures }) {
  if (!figures) return null;
  const rows = [
    ['Monthly income', inr(figures.monthly_income)], ['Total monthly dues', inr(figures.total_monthly_dues)],
    ['Dues / income', pct(figures.debt_to_income)], ['Left after dues', inr(figures.disposable_income)],
    ['Room for a new EMI', inr(figures.emi_headroom)], ['Left if income falls 20%', inr(figures.stressed_disposable_income)],
    ['Late payments', figures.due_count === null ? '—' : `${figures.late_payment_count} of ${figures.due_count}`],
    ['Income variation', pct(figures.income_variation)],
  ];
  return (
    <div className="grid grid-cols-2 md:grid-cols-4 gap-2">
      {rows.map(([k, v]) => (
        <div key={k} className="rounded-xl bg-black/20 border border-white/10 p-2">
          <div className="text-[10px] uppercase tracking-wider text-gray-400">{k}</div>
          <div className="text-white font-bold">{v}</div>
        </div>
      ))}
    </div>
  );
}

function AgentFindings({ steps }) {
  const out = (k) => (steps[k] && steps[k].output) || null;
  const fin = out('financial_analysis');
  const fraud = out('fraud_check');
  const inv = out('fraud_investigation');
  const credit = out('credit_risk');
  return (
    <div className="space-y-3">
      <Section title="Financial Analysis" icon="💰" defaultOpen={false}>
        {!fin ? <p className="italic text-gray-400 text-xs">No output.</p> : <>
          <div className="flex gap-2 flex-wrap"><Chip cls={LEVEL_CLS[fin.insights.risk_level]}>risk {pretty(fin.insights.risk_level)}</Chip><Chip>confidence {fin.insights.confidence}</Chip></div>
          <p>{fin.insights.summary}</p>
          <List items={fin.insights.key_observations} render={o => <><Chip cls={o.impact === 'positive' ? LEVEL_CLS.low : o.impact === 'negative' ? LEVEL_CLS.high : undefined}>{o.impact}</Chip> <b className="text-white">{o.observation}</b> — {o.explanation}</>} />
        </>}
      </Section>
      <Section title="Fraud Detection" icon="🔎" defaultOpen={false}>
        {!fraud ? <p className="italic text-gray-400 text-xs">No output.</p> : <>
          <div className="flex gap-2 flex-wrap"><Chip cls={LEVEL_CLS[fraud.assessment.suspicion_level]}>suspicion {fraud.assessment.suspicion_level}</Chip><Chip>{fraud.automated_checks.length} automated check(s) flagged</Chip></div>
          <p>{fraud.assessment.summary}</p>
          <List items={fraud.assessment.findings} empty="No suspicious findings." render={f => (
            <div className="rounded-xl border border-white/10 bg-black/20 p-2 space-y-1">
              <div className="flex gap-2 items-center flex-wrap"><Chip cls={LEVEL_CLS[f.severity]}>{f.severity}</Chip><b className="text-white">{f.title}</b></div>
              <p>{f.explanation}</p>
              <p className="text-xs text-gray-300"><b>Possible innocent reason:</b> {f.innocent_explanation}</p>
              <p className="text-xs text-sky-200"><b>Verify:</b> {f.verification_step}</p>
            </div>
          )} />
        </>}
      </Section>
      <Section title="Fraud Investigation" icon="🕵️" defaultOpen={false}>
        {!inv ? <p className="italic text-gray-400 text-xs">{(steps.fraud_investigation && steps.fraud_investigation.reason) || 'Not run.'}</p> : <>
          <Chip cls={inv.investigation.outcome === 'likely_benign' ? LEVEL_CLS.low : inv.investigation.outcome === 'concerns_confirmed' ? LEVEL_CLS.high : LEVEL_CLS.medium}>{pretty(inv.investigation.outcome)}</Chip>
          <p>{inv.investigation.summary}</p>
          <List items={inv.investigation.finding_reviews} render={f => <><Chip>{f.verdict}</Chip> Finding {f.finding_index + 1}: {f.reasoning}</>} />
          <h6 className="font-bold text-white">Verification checklist</h6>
          <List items={inv.investigation.verification_checklist} render={c => <><b className="text-white">{c.item}</b> <Chip>{c.document}</Chip> — {c.what_to_look_for}</>} />
        </>}
      </Section>
      <Section title="Credit Risk Assessment" icon="⚖️" defaultOpen={false}>
        {!credit ? <p className="italic text-gray-400 text-xs">{(steps.credit_risk && (steps.credit_risk.reason || (steps.credit_risk.error && steps.credit_risk.error.message))) || 'Not run.'}</p> : <>
          <div className="flex gap-2 flex-wrap"><Chip cls={LEVEL_CLS[credit.assessment.risk_level]}>risk {pretty(credit.assessment.risk_level)}</Chip><Chip>{pretty(credit.assessment.suggested_action)}</Chip><Chip>confidence {credit.assessment.confidence}</Chip></div>
          <p>{credit.assessment.summary}</p>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
            {['repayment_capacity', 'income_stability', 'obligations', 'repayment_behaviour'].map(k => (
              <div key={k} className="rounded-xl border border-white/10 bg-black/20 p-2">
                <div className="flex justify-between"><b className="text-white capitalize">{pretty(k)}</b><Chip>{pretty(credit.assessment[k].assessment)}</Chip></div>
                <p className="text-xs mt-1">{credit.assessment[k].explanation}</p>
              </div>
            ))}
          </div>
          <List items={credit.assessment.risk_factors} render={f => <><Chip cls={f.effect === 'reduces_risk' ? LEVEL_CLS.low : LEVEL_CLS.high}>{f.effect === 'reduces_risk' ? '↓ risk' : '↑ risk'}</Chip> <b className="text-white">{f.factor}</b> — {f.explanation}</>} />
        </>}
      </Section>
    </div>
  );
}

function ReviewCase({ review }) {
  if (!review.checklist.length && !review.questions_for_applicant.length) return null;
  return (
    <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
      <div>
        <h5 className="font-bold text-white mb-2">✔️ What to check</h5>
        <List items={review.checklist} render={c => (
          <><b className="text-white">{c.item}</b>{c.document && <> <Chip>{c.document}</Chip></>}{c.what_to_look_for && <span className="text-gray-300"> — {c.what_to_look_for}</span>}</>
        )} />
      </div>
      <div>
        <h5 className="font-bold text-white mb-2">❓ Questions for the applicant</h5>
        <List items={review.questions_for_applicant} render={q => q} />
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- panel

export default function AIAssessmentPanel({ detailId, aiReview, onAuthError, onReviewChange }) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  const load = useCallback(async (refresh) => {
    setLoading(true);
    setError('');
    try {
      const res = await axios.get(`/admin/requests/${detailId}/assessment`, { params: refresh ? { refresh: 'all' } : {} });
      setData(res.data);
      const review = res.data.report.review;
      onReviewChange && onReviewChange(detailId, { required: review.required, status: review.status, priority: review.priority });
    } catch (err) {
      if (onAuthError && onAuthError(err)) return;
      setError(err.response?.data?.error || 'The AI assessment could not be run. Please try again.');
    } finally {
      setLoading(false);
    }
  }, [detailId, onAuthError, onReviewChange]);

  // If the assessment has run before, its results are cached: load them straight away.
  useEffect(() => {
    if (aiReview && !data && !loading && !error) load(false);
  }, [aiReview, data, loading, error, load]);

  return (
    <div className="mt-6 pt-6 border-t border-white/10 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h4 className="text-lg font-bold text-white flex items-center gap-2">🤖 AI Assessment</h4>
          <p className="text-xs text-[#b8cfff]">Specialised AI agents analyse the submission; a routing workflow decides whether it needs a person. You always make the final decision.</p>
        </div>
        <div className="flex gap-2">
          {!data && (
            <button onClick={() => load(false)} disabled={loading}
              className="px-4 py-2 rounded-xl text-sm font-bold bg-gradient-to-r from-[#4f8cfb] to-[#a770ef] text-white shadow disabled:opacity-50">
              {loading ? 'Running…' : 'Run AI assessment'}
            </button>
          )}
          {data && (
            <button onClick={() => load(true)} disabled={loading}
              className="px-4 py-2 rounded-xl text-xs font-bold bg-white/10 hover:bg-white/20 text-[#b8cfff] disabled:opacity-50">
              {loading ? 'Re-running…' : '↻ Re-run all agents'}
            </button>
          )}
        </div>
      </div>

      {loading && (
        <div className="flex items-center gap-3 text-sm text-[#b8cfff] bg-white/5 border border-white/10 rounded-2xl p-4">
          <div className="w-6 h-6 border-4 border-[#4f8cfb]/20 border-t-[#a770ef] rounded-full animate-spin" />
          Running the agents. A first assessment can take a few minutes; cached results load instantly.
        </div>
      )}
      {error && <div className="p-3 rounded-xl bg-red-500/20 border border-red-500/40 text-red-300 text-sm">⚠️ {error}</div>}

      {data && !loading && (
        <div className="space-y-4">
          <OutcomeBanner report={data.report} />
          <Section title="Agent pipeline" icon="🧩"><Pipeline steps={data.steps} /></Section>
          <Section title="How the workflow decided" icon="🧭"><RoutingPath path={data.report.path} /></Section>
          {data.report.review.required && (
            <Section title="Review case" icon="📋"><ReviewCase review={data.report.review} /></Section>
          )}
          <Section title="Credit score (ML model)" icon="📈"><ModelScore overview={data.report.overview} /></Section>
          <Section title="Key figures" icon="🔢" defaultOpen={false}>
            <KeyFigures figures={data.steps.recommendation?.output?.key_figures} />
          </Section>
          <Section title="Final credit assessment report" icon="📝"><FinalReport rec={data.report.assessment_report} /></Section>
          <Section title="Findings by agent" icon="🔬" defaultOpen={false}><AgentFindings steps={data.steps} /></Section>
        </div>
      )}
    </div>
  );
}
