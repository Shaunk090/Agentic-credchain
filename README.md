# Agentic CredChain

AI-assisted credit assessment for gig workers who have no credit history.

**[Live demo](https://credchain-vigp.onrender.com)** (free hosting: the first load can take about a minute)

## Try it yourself

The site is on free hosting. **First open the [AI service](https://credchain-ai.onrender.com/agents) and wait up to a minute until text appears**, then open the [live demo](https://credchain-vigp.onrender.com).

**1. Apply as a gig worker**

1. Download the five files in [`sample-documents`](sample-documents).
2. Click **Log In** and create an account with any email.
3. Fill in the sign-up form with **made-up details**. Use any 12 digits for Aadhaar, the format `ABCDE1234F` for PAN, any 10 digits for phone, and `Swiggy` as the platform.
4. Open **Update Details**, enter the values below, upload the files and submit.

| Field | Value |
|---|---|
| Monthly income | 32000 |
| Due 1 | Rent, Landlord, 7000, due 20 Nov 2026, not late |
| Due 2 | Phone, Telco, 599, due 25 Nov 2026, not late |
| Rating | 5 stars |
| Years with the platform | 4 |
| Weekly hours | 45 |

**2. Review it as an admin**

1. Open the [admin page](https://credchain-vigp.onrender.com/admin) and log in with the reviewer login provided with the submission or admin user name: admin1 and admin password : Shaun
2. Open the application and click **Run AI assessment**. It takes 1-2 minutes.
3. Read the report, then accept or reject. The applicant can now see the result under **View Score**.

**To see the fraud agents work,** apply again from **Update Details**, but mark Rent as **30 days late** with a due date **5 days ago**. That's impossible, so it should be flagged and sent to human review.

## The problem

Delivery riders, drivers and freelancers may earn every month, but lenders usually ask for salary slips and a credit history. Many gig workers have neither, and checking each application by hand is slow and inconsistent.

## The solution

CredChain assesses what gig workers do have: income, dues, payment record, work hours, platform rating and time on the platform.

- A **machine-learning model** produces a credit score.
- A team of **AI agents** analyses the application, looks for suspicious records and explains the result.
- A **person** always makes the final decision.

## How it works

```mermaid
flowchart TD
    A[Application] --> B[Financial Analysis Agent]
    A --> C[Fraud Detection Agent]
    A --> D[Random Forest credit score]
    B --> T{Suspicious?}
    C --> T
    D --> T
    T -- Yes --> I[Fraud Investigation Agent]
    T -- No --> R[Credit Risk Agent]
    I -- Serious concerns --> H[Human review]
    I -- Otherwise --> R
    R --> U{Any doubt?}
    U -- Yes --> H
    U -- No --> Y[Ready for decision]
    H --> F[Recommendation Agent: final report]
    Y --> F
    F --> X[Admin accepts or rejects]
```

| Agent | What it does |
|---|---|
| **Financial Analysis** | Assesses income, dues, payment history and employment |
| **Fraud Detection** | Finds inconsistent dates, implausible figures and suspicious changes between submissions |
| **Fraud Investigation** | Examines suspicious findings and lists what the admin should verify. Runs only when needed |
| **Credit Risk** | Judges whether the applicant can afford new credit |
| **Recommendation** | Combines everything into one report with strengths, weaknesses, risks and next steps |

## Design decisions

- **The LLM never sets the credit score.** The score comes only from the Random Forest model, and any other score the LLM writes is rejected.
- **Code does the arithmetic.** Figures such as dues-to-income are calculated exactly; the agents interpret them.
- **Agents are checked.** Each reply must match a fixed schema and pass consistency checks. A failed reply is retried once with feedback.
- **Failures are handled.** If an agent is unavailable, the workflow records it and sends the case to a person.
- **Missing is not zero.** Missing information is treated as unknown.
- **Identity stays private.** Name, Aadhaar, PAN and contact details are never sent to the LLM.

## Tech stack

| Part | Technology |
|---|---|
| Frontend | React, Tailwind CSS, Auth0 |
| Backend | Node.js, Express, MongoDB Atlas, Cloudinary |
| AI service | Python, Flask, LangGraph, Groq |
| Credit score | scikit-learn Random Forest |
| Hosting | Render |

## Run it locally

You need Node.js 20, Python 3.11, a MongoDB database, and Groq, Cloudinary and Auth0 accounts.

1. Copy `server/.env.example` to `server/.env` and `API/.env.example` to `API/.env`, then fill them in.
2. Create `credchain-frontend/.env` with `REACT_APP_AUTH0_DOMAIN` and `REACT_APP_AUTH0_CLIENT_ID`. In Auth0, allow `http://localhost:3000` as a callback, logout and web-origin URL.
3. Start each part in its own terminal, from the project folder:

```bash
# Backend
cd server
npm install
node server.js
```

```bash
# AI service
cd API
python -m venv venv
venv\Scripts\activate        # macOS/Linux: source venv/bin/activate
pip install -r requirements.txt
python app.py
```

```bash
# Frontend: http://localhost:3000
cd credchain-frontend
npm install
npm start
```

## Tests

```bash
cd API
python -m unittest discover -s tests
```

The suite has 124 tests covering the agents, routing and failure handling. LLM replies are simulated, so it runs offline and free.

