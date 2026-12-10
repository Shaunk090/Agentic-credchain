# Running CredChain locally

Secrets are not stored in this repo. Each `.env` file has a `.env.example` next to it showing the variable names you need. Copy it and fill in the values.

## What you need installed

- Node.js 18 or newer
- Python 3.8 or newer
- MongoDB running locally on port 27017 (MongoDB Community Server, or `docker run -d -p 27017:27017 mongo`)
- MetaMask in your browser, set to the Sepolia test network

## 1. Clone and create your env files

```bash
git clone https://github.com/soham200521/CredChain.git
cd CredChain
cp server/.env.example server/.env
```

On Windows, use `copy` instead of `cp`.

Fill in `server/.env`:

| Variable | Where to get it |
|---|---|
| `CONNECTION_STRING` | Leave as `mongodb://localhost:27017/credchain` |
| `KEY` | Make your own: `node -e "console.log(require('crypto').randomBytes(32).toString('hex'))"` |
| `CLOUDINARY_*` | Ask Soham privately, or make a free Cloudinary account and use your own |
| `ADMIN_1_ID` … `ADMIN_4_PASS` | Pick your own admin logins for your local copy |

You only need the root `.env` and `API/.env` if you are deploying the contract or running `API/blockchain.py`. Running the app, compiling and testing do not need them.

**Never paste real secrets into the repo, an issue, a PR or a commit message.** Share them in a private message, and change them if they ever leak.

## 2. Install and run (each in its own terminal)

```bash
# Smart contracts (compile and test only, no wallet key needed)
npm install
npx hardhat test

# Backend server, http://localhost:5000
cd server
npm install
node server.js

# Credit-score API, http://localhost:5001
cd API
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
python app.py

# Frontend, http://localhost:3000
cd credchain-frontend
npm install
npm start
```

## AI agents (optional)

The Flask API (port 5001) also hosts the AI agents in `API/agents/`. Each is built with LangGraph and uses an LLM through Groq:

- **Financial Analysis Agent:** analyses an applicant's income, dues, payment history and employment. It returns a structured analysis with key observations and explanations.
- **Fraud Detection Agent:** checks a submission, and the same applicant's earlier submissions, for inconsistencies, unusual payment patterns and suspicious records. It returns findings with explanations, a possible innocent reason and a verification step for each. Admins only; applicants never see it.
- **Fraud Investigation Agent:** a closer look, run only when the fraud check found something. For each finding it decides whether the data supports it, explains it or leaves it unclear. It then gives an outcome (concerns confirmed, likely benign or inconclusive), a verification checklist naming the document to check, and questions for the applicant. Admins only.
- **Credit Risk Assessment Agent:** assesses repayment capacity, income stability, dues and obligations. It builds on the outputs of the other agents and the model credit score. A high fraud suspicion always means "needs review". Admins only.
- **Recommendation Agent:** combines every output into the final credit assessment report. It covers strengths, weaknesses, risks (likelihood, impact, mitigation), recommendations for the lender and the applicant, where the components agree or disagree, and an overall recommendation consistent with the routing. Admins only.
  - **The credit score is always the Random Forest model's prediction.** It is attached to the report by code, with the score page's bands; the report written by the LLM has no score field.
  - The LLM only sees the score's band, and any other credit-score number it writes is rejected and then removed.

**Credit-assessment workflow** (`API/workflows/credit_assessment/`): a LangGraph graph that orchestrates the agents over one shared state and routes each application by what the agents find:

```
prepare -> [financial_analysis | fraud_check | ml_score] (in parallel) -> triage
triage:              suspicion medium/high or a high-severity finding -> fraud_investigation; otherwise -> credit_risk
post_investigation:  high suspicion or concerns confirmed -> human_review (credit risk not run); otherwise -> credit_risk
uncertainty_check:   any doubt -> human_review; otherwise -> decision_ready
human_review / decision_ready -> recommendation -> report
```

- **What counts as doubt:**
  - low confidence in the credit risk assessment or the financial analysis
  - a "needs review" or "not recommended" suggested action
  - unresolved consistency warnings
  - missing inputs, a failed fraud check, or a failed or inconclusive investigation
  - the model score and the AI risk level more than one level apart
- **human_review** builds a review case: priority, reasons, a checklist and questions for the applicant. **decision_ready** marks an application with no doubts. The admin decides either way.
- **Explained routing:** every routing decision and its reasons are in the report's `path`. The latest outcome also appears as `aiReview` in the admin request list.
- **Caching and failures:** each step reuses a cached output unless refreshed. A failed step is recorded and routed, never fatal.

- **On screen:**
  - **Admins** (Verify Docs page): each application card has an **AI Assessment** panel. It shows whether human review is required (with priority and reasons) or the application is ready for decision; every agent with its status and duration; how the workflow routed and why; the review checklist and questions for the applicant; the ML credit score, labelled as the model's; the final report; and each agent's findings. The card header shows an AI review badge.
  - **Applicants** (Credit Score page): a "How your application was assessed" section lists each step with a simple status and says whether a person will review the application. Once accepted, it adds their financial picture and tips. It never mentions fraud checks, suspicion or review reasons, and the step list looks the same whether or not anything was flagged. It only reads saved results (`GET /assessment-status`); it never starts AI calls.
- **LLM access (Groq):** set `GROQ_API_KEY` in `API/.env` (get one at https://console.groq.com/keys; see `API/.env.example`). Optionally set `GROQ_MODEL` (default `openai/gpt-oss-120b`; `qwen/qwen3.8-27b` is faster; it must support JSON mode). Without a key, the analysis endpoints return `503` with code `llm_not_configured`. Everything else in CredChain keeps working. Groq's free tier has per-minute and per-day limits; a rate-limited step returns `llm_rate_limited`, the application goes to human review, and it can be re-run later.
- **Errors:** failures return a status and a `code`, for example `llm_rate_limited` (429, with `Retry-After`), `llm_unavailable` (503) or `insufficient_data` (422). Failed analyses are never cached.
- **Endpoints on the backend (port 5000):**
  - `GET /analysis`: the logged-in applicant's insights, once their details are accepted.
  - `GET /admin/requests/:id/analysis`: an admin's view of any submission. Add `?refresh=true` to regenerate it.
  - `GET /admin/requests/:id/fraud-check`: admin only. Add `?refresh=true` to regenerate it.
  - `GET /admin/requests/:id/assessment`: admin only. Runs the whole workflow and returns every step's output and status plus the report. `?refresh=all`, or a comma-separated list such as `?refresh=fraud_check`, regenerates those steps (`financial_analysis`, `fraud_check`, `fraud_investigation`, `credit_risk`, `recommendation`). If nothing is cached yet, it makes four LLM calls, or five when an investigation is needed. The financial analysis and fraud check run at the same time.
  - `GET /admin/requests/:id/report`: admin only. The final credit assessment report, with `credit_score` (the model's prediction), the review case and the key figures. `?refresh=true` regenerates the report.
  - `GET /admin/requests/:id/credit-risk`: admin only. Runs the same workflow and returns only the credit risk assessment. `?refresh=true` regenerates it. If the application was routed to human review before credit risk was assessed, it returns `routed_to_human_review: true` with the review case.
- **Caching:** AI results are saved on the submission, so repeat views don't call the LLM again.
- **Tests:** `cd API && python -m unittest discover -s tests -v`. These run offline with the LLM stubbed out.

## 3. Deploying the contract (only the person who owns the deploy wallet)

1. Copy `.env.example` to `.env` and set `PRIVATE_KEY` to a testnet-only wallet with some Sepolia ETH.
2. Run `npx hardhat run scripts/deploy.js --network sepolia`.
3. Put the printed address in:
   - `credchain-frontend/src/components/ScoreDisplay.jsx`
   - your `.env`
   - `API/.env`
4. Commit only the `ScoreDisplay.jsx` change.

## Troubleshooting

- **`npm install` fails with ERESOLVE:** make sure you have the latest `.npmrc` from the repo (run `git pull`).
- **`Error HH8` from Hardhat:** you have an old `hardhat.config.js`; run `git pull`.
- **Server can't connect to the database:** MongoDB isn't running.
- **`ImportError: geth_poa_middleware`:** reinstall with `pip install -r requirements.txt`, which pins web3 below v7.
