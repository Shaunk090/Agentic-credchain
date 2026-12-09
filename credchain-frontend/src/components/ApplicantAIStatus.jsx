import { useEffect, useState } from 'react';
import axios from 'axios';

// Applicant's view of the AI-powered assessment: which steps ran, whether a
// person will review the application, and (once their details are accepted)
// personal insights and tips. The server leaves out anything about fraud
// checks beyond whether they ran.

const STATUS = {
  completed: { label: 'Completed', icon: '✓', cls: 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40', dot: 'bg-emerald-400' },
  not_needed: { label: 'Not needed', icon: '–', cls: 'bg-white/10 text-gray-300 border-white/20', dot: 'bg-gray-400' },
  not_run: { label: 'Handled by our team', icon: '👤', cls: 'bg-sky-500/20 text-sky-300 border-sky-500/40', dot: 'bg-sky-400' },
  unavailable: { label: 'Delayed', icon: '…', cls: 'bg-amber-500/20 text-amber-300 border-amber-500/40', dot: 'bg-amber-400' },
  pending: { label: 'Waiting', icon: '○', cls: 'bg-white/5 text-gray-400 border-white/10', dot: 'bg-gray-500' },
};

const IMPACT = {
  positive: 'text-emerald-300',
  negative: 'text-rose-300',
  neutral: 'text-[#b8cfff]',
};

export default function ApplicantAIStatus() {
  const [data, setData] = useState(null);

  useEffect(() => {
    axios.get('/assessment-status')
      .then(res => setData(res.data))
      .catch(() => setData(null)); // no submission yet, or not logged in: show nothing
  }, []);

  if (!data) return null;

  return (
    <div className="bg-white/10 backdrop-blur-xl rounded-3xl p-6 md:p-8 shadow-[0_0_40px_#4f8cfb35] border border-[#4f8cfb]/30 space-y-6 text-left">
      <div>
        <h2 className="text-2xl font-bold text-white flex items-center gap-3"><span>🤖</span> How your application was assessed</h2>
        <p className="text-[#b8cfff] text-sm mt-1">
          Several AI assistants review your details, each focused on one area. Your credit score itself comes from our
          machine-learning model. A person always makes the final decision.
        </p>
      </div>

      {!data.started ? (
        <p className="text-[#b8cfff] bg-white/5 border border-white/10 rounded-2xl p-4">
          ⏳ Your assessment hasn't started yet. It begins when our team picks up your application.
        </p>
      ) : (
        <div className={`rounded-2xl p-4 border ${data.humanReview.required ? 'bg-sky-500/10 border-sky-500/40' : 'bg-emerald-500/10 border-emerald-500/40'}`}>
          <div className="font-bold text-white flex items-center gap-2">
            {data.humanReview.required ? '👤 Personal review' : '✅ Automated checks complete'}
          </div>
          <p className="text-sm text-[#d6e2ff] mt-1">{data.humanReview.message}</p>
        </div>
      )}

      <ol className="space-y-3">
        {data.steps.map((step, i) => {
          const s = STATUS[step.status] || STATUS.pending;
          return (
            <li key={step.id} className="flex items-start gap-4">
              <div className="flex flex-col items-center">
                <span className={`w-8 h-8 rounded-full flex items-center justify-center text-sm font-bold border ${s.cls}`}>{s.icon}</span>
                {i < data.steps.length - 1 && <span className="w-px h-6 bg-white/15 mt-1" />}
              </div>
              <div className="flex-1 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-1">
                <div>
                  <div className="text-white font-semibold">{step.label}</div>
                  <div className="text-xs text-[#b8cfff]">{step.description}</div>
                </div>
                <span className={`self-start sm:self-center px-3 py-0.5 rounded-full text-[11px] font-bold uppercase tracking-wider border ${s.cls}`}>{s.label}</span>
              </div>
            </li>
          );
        })}
      </ol>

      {data.insights && (
        <div className="space-y-4 pt-2 border-t border-white/10">
          {data.insights.summary && (
            <div>
              <h3 className="text-lg font-bold text-white mb-1">Your financial picture</h3>
              <p className="text-[#d6e2ff] text-sm">{data.insights.summary}</p>
            </div>
          )}
          {data.insights.keyObservations.length > 0 && (
            <ul className="space-y-2">
              {data.insights.keyObservations.map((o, i) => (
                <li key={i} className="text-sm">
                  <span className={`font-semibold ${IMPACT[o.impact] || IMPACT.neutral}`}>{o.observation}.</span>{' '}
                  <span className="text-[#b8cfff]">{o.explanation}</span>
                </li>
              ))}
            </ul>
          )}
          {data.insights.recommendations.length > 0 && (
            <div>
              <h3 className="text-lg font-bold text-white mb-2">Ways to strengthen your profile</h3>
              <ul className="space-y-2">
                {data.insights.recommendations.map((r, i) => (
                  <li key={i} className="rounded-xl bg-white/5 border border-white/10 p-3 text-sm">
                    <div className="text-white font-semibold">💡 {r.action}</div>
                    <div className="text-[#b8cfff] text-xs mt-0.5">{r.rationale}</div>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
