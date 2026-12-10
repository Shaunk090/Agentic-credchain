require('dotenv').config({ path: require('path').join(__dirname, '.env') }) // server/.env, whatever folder it is started from
const cors = require('cors');
require('./connection/connection')
const express=require('express');
const multer = require('multer');
const cloudinary = require('cloudinary').v2;
const streamifier = require('streamifier');
const fs = require('fs');
const os = require('os');
const cooki_parser=require('cookie-parser');
const User=require('./models/user');
const {gentoken}=require('./jsonwebtoken/jwt');
const path = require('path');
const {isloggedin}=require('./middleware/isloogedin')
const {isAdmin, genAdminToken, ADMIN_COOKIE, ADMIN_SESSION_MS}=require('./middleware/isAdmin')
const {buildModelFeatures}=require('./utils/modelFeatures')
const {buildFinancialProfile, buildFraudProfile, buildWorkflowInput}=require('./utils/agentProfile')
const crypto = require('crypto');
const mongoose = require('mongoose');
const Detail=require('./models/details')
const app=express();

// Session cookie for applicants: not readable from page scripts.
// Cookies are sent only over HTTPS in production (Render serves HTTPS).
const SECURE_COOKIES = process.env.NODE_ENV === 'production';
const USER_COOKIE_OPTS = { httpOnly: true, sameSite: 'lax', secure: SECURE_COOKIES, maxAge: 7 * 24 * 60 * 60 * 1000 };
app.use(express.urlencoded({extended:true}))
app.use(cooki_parser());
app.use(express.json());

const storage = multer.memoryStorage();
const upload = multer({ storage });

cloudinary.config({
    cloud_name: process.env.CLOUDINARY_CLOUD_NAME,
    api_key: process.env.CLOUDINARY_API_KEY,
    api_secret: process.env.CLOUDINARY_API_SECRET,
    timeout: 120000,
  });


app.use(cors({
    origin: process.env.CLIENT_ORIGIN || 'http://localhost:3000', // the frontend dev server; in production the frontend is served from this same server
    credentials: true // allow cookies to be sent
  }));

app.get('/isregistered', async (req, res) => {
    try {
        const { email } = req.query;
        

        const user = await User.findOne({ email });
        if (!user) {
            return res.status(401).json({ registered: false });
        }

        const token = gentoken(user);
        return res.status(200).cookie('token', token, USER_COOKIE_OPTS).json({ registered: true });
    } 
    catch (err) {
        console.error('Server error in /isregistered:', err);
        res.status(500).json({ error: 'Internal Server Error' });
    }
});

app.get('/logout', (req, res) => {
    res.clearCookie('token');

    res.status(200).json({ message: 'Logged out' });
});

app.post('/signup', async (req, res) => {
    try {
        const { firstName, lastName, aadhar,platform, pan, phone, address } = req.body.formData;
        const email = req.body.email;

        // Corrected queries
        const user = await User.findOne({ email }) 
                  || await User.findOne({ aadhar }) 
                  || await User.findOne({ PAN: pan });

                  if (user) {
                    return res.status(409).json({ message: "User already exists. Please check the details." });
                  }

        const myuser = await User.create({
            firstName,
            lastName,
            aadhar,
            platform,
            PAN: pan,
            mobileNo: phone,
            address,
            email
        });

        const token = gentoken(myuser);  // Make sure jwt() is defined and valid
        return res.status(200).cookie('token', token, USER_COOKIE_OPTS).json({ message: 'User created successfully' });
    } catch (err) {
        console.error('Error in /signup:', err);
        return res.status(500).json({ error: 'Internal Server Error' });
    }
});




// Document Proxy Endpoint to stream PDFs safely from Cloudinary
const https = require('https');
const http = require('http');

// Only documents stored on Cloudinary may be fetched through this proxy.
const isCloudinaryUrl = (value) => {
  try {
    const u = new URL(value);
    return u.protocol === 'https:' && u.hostname === 'res.cloudinary.com';
  } catch {
    return false;
  }
};

app.get('/view-document', isAdmin, (req, res) => {
  const targetUrl = req.query.url;
  const isDownload = req.query.download === 'true';

  if (!targetUrl) {
    return res.status(400).send('Document URL is required');
  }
  if (!isCloudinaryUrl(targetUrl)) {
    return res.status(400).send('Only Cloudinary document URLs are allowed');
  }

  const fetchDocument = (urlToFetch, hasRetried = false) => {
    if (!isCloudinaryUrl(urlToFetch)) {
      return res.status(400).send('Document redirected to a non-Cloudinary URL');
    }
    const client = urlToFetch.startsWith('https') ? https : http;

    client.get(urlToFetch, (cloudinaryRes) => {
      // Follow redirects if any
      if (cloudinaryRes.statusCode >= 300 && cloudinaryRes.statusCode < 400 && cloudinaryRes.headers.location) {
        return fetchDocument(cloudinaryRes.headers.location, hasRetried);
      }

      if (cloudinaryRes.statusCode !== 200) {
        console.error(`Cloudinary returned status ${cloudinaryRes.statusCode} for URL: ${urlToFetch}`);

        // Smart fallback: If /raw/upload/ fails with 404, try /image/upload/ (or vice-versa)
        if (cloudinaryRes.statusCode === 404 && !hasRetried) {
          let fallbackUrl = null;
          if (urlToFetch.includes('/raw/upload/')) {
            fallbackUrl = urlToFetch.replace('/raw/upload/', '/image/upload/').replace(/\.pdf$/i, '');
          } else if (urlToFetch.includes('/image/upload/')) {
            fallbackUrl = urlToFetch.replace('/image/upload/', '/raw/upload/');
            if (!fallbackUrl.endsWith('.pdf')) fallbackUrl += '.pdf';
          }

          if (fallbackUrl) {
            console.log(`Retrying with fallback URL: ${fallbackUrl}`);
            return fetchDocument(fallbackUrl, true);
          }
        }

        return res.status(cloudinaryRes.statusCode).send(`Failed to fetch document from Cloudinary (HTTP ${cloudinaryRes.statusCode})`);
      }

      res.setHeader('Content-Type', cloudinaryRes.headers['content-type'] || 'application/pdf');
      res.setHeader(
        'Content-Disposition',
        isDownload ? 'attachment; filename="document.pdf"' : 'inline; filename="document.pdf"'
      );

      cloudinaryRes.pipe(res);
    }).on('error', (err) => {
      console.error('Error proxying document:', err);
      res.status(500).send('Error streaming document');
    });
  };

  fetchDocument(targetUrl);
});

// isloggedin runs first so files from logged-out requests are never parsed.
app.post('/upload-pdf', isloggedin, upload.fields([
  { name: 'dueCertificates', maxCount: 1 },
  { name: 'ratingsImage', maxCount: 1 },
  { name: 'joiningCertificate', maxCount: 1 },
  { name: 'weeklyWorkHoursPdf', maxCount: 1 },
  { name: 'bankStatement', maxCount: 1 }
]), async (req, res) => {
  try {
    const { _id, firstName } = req.user;
    const folderName = `${_id}_${firstName}`;
    const files = req.files;
    
    // Validate files exist
    if (!files || Object.keys(files).length === 0) {
      return res.status(400).json({ error: "No files uploaded" });
    }

    // Process all files in parallel - use resource_type 'auto' for everything
    // PDFs get stored under /image/upload/ which lets us render pages as images
    const uploadEntries = Object.entries(files);
    const uploadPromises = uploadEntries.map(async ([fieldName, fileArray]) => {
      const file = fileArray[0];
      const originalName = path.parse(file.originalname).name
        .trim()
        .replace(/[^a-zA-Z0-9-_]/g, '_')
        .replace(/\s+/g, '_');

      const isPdf = file.mimetype === 'application/pdf' || file.originalname.toLowerCase().endsWith('.pdf');

      const result = await new Promise((resolve, reject) => {
        const stream = cloudinary.uploader.upload_stream(
          {
            resource_type: isPdf ? 'raw' : 'auto',
            folder: folderName,
            public_id: isPdf ? `${originalName}_${Date.now()}.pdf` : `${originalName}_${Date.now()}`,
            overwrite: true,
            invalidate: true,
            timeout: 120000,
          },
          (error, res) => error ? reject(error) : resolve(res)
        );
        streamifier.createReadStream(file.buffer).pipe(stream);
      });

      return [fieldName, result.secure_url];
    });

    const resultsArray = await Promise.all(uploadPromises);
    const uploadResults = Object.fromEntries(resultsArray);

    res.json({
      message: 'All files uploaded successfully',
      urls: uploadResults
    });
  } catch (error) {
    console.error('Upload error:', error);
    res.status(500).json({ error: 'File upload failed: ' + (error.message || 'Unknown error') });
  }
});

app.post('/submitdetails', isloggedin, async (req, res) => {
  try {
    const { monthlyIncome, dues, rating, duration, hours, documents } = req.body;

    // Validate required fields (checking for undefined/null instead of falsy to allow 0 values)
    if (
      monthlyIncome === undefined || monthlyIncome === null ||
      !Array.isArray(dues) ||
      rating === undefined || rating === null ||
      duration === undefined || duration === null ||
      hours === undefined || hours === null
    ) {
      return res.status(400).json({ message: "Missing required fields" });
    }

    const isNonNegative = (v) => typeof v === 'number' && Number.isFinite(v) && v >= 0;
    if (!isNonNegative(monthlyIncome)) {
      return res.status(400).json({ message: "Monthly income must be a non-negative number" });
    }
    if (!isNonNegative(duration)) {
      return res.status(400).json({ message: "Duration must be a non-negative number" });
    }
    if (!isNonNegative(hours) || hours > 168) {
      return res.status(400).json({ message: "Weekly work hours must be between 0 and 168" });
    }
    if (!Number.isInteger(rating) || rating < 1 || rating > 5) {
      return res.status(400).json({ message: "Rating must be a whole number from 1 to 5" });
    }
    if (dues.some(due => !due || !isNonNegative(due.amount) || (due.isLate && !(Number(due.daysLate) >= 1)))) {
      return res.status(400).json({ message: "Each due needs a non-negative amount, and late dues need days late of at least 1" });
    }

    const newEntry = new Detail({
      monthlyIncome,
      dues,
      rating,
      duration,
      hours,
      documents,
      user: req.user._id
    });

    await newEntry.save();

    // Add the detail reference to the user
    await User.findByIdAndUpdate(
      req.user._id,
      { $push: { details: newEntry._id } },
      { new: true }
    );

    res.status(201).json({ message: "Data saved successfully" });

  } catch (error) {
    console.error("Error saving financial details:", error);
    res.status(400).json({ message: error.message || "Invalid data format" });
  }
});

app.get("/getdetails", isloggedin, async (req, res) => {
  try {
    // 1. Get user's latest financial details
    const latestDetails = await Detail.findOne({ user: req.user._id })
      .sort({ dateToday: -1 })
      .lean();



    if (!latestDetails) {
      return res.status(404).json({ error: "No financial details found" });
    }

    // 2. Get user's basic info
    const userData = await User.findById(req.user._id)
      .select('firstName lastName email platform mobileNo')
      .lean();

    const latestStatus = latestDetails.verified || 'pending';

    // Only build predictionData if the latest submission has been ACCEPTED by Admin
    let predictionData = null;
    let activeDetailsFormatted = null;

    if (latestStatus === 'accepted') {
      predictionData = buildModelFeatures(latestDetails, userData.platform);

      activeDetailsFormatted = {
        income: latestDetails.monthlyIncome,
        duration: latestDetails.duration,
        hours: latestDetails.hours,
        rating: latestDetails.rating,
        dues: (latestDetails.dues || []).map(due => ({
          title: due.title,
          amount: due.amount,
          dueDate: due.dueDate,
          organization: due.organization,
          status: due.isLate ? `Late (${due.daysLate} days)` : 'On time'
        }))
      };
    }

    res.status(200).json({
      userInfo: {
        name: `${userData.firstName} ${userData.lastName}`,
        email: userData.email,
        platform: userData.platform,
        phone: userData.mobileNo
      },
      latestStatus: latestStatus,
      adminRemark: latestDetails.adminRemark || '',
      financialDetails: {
        verificationStatus: latestStatus,
        adminRemark: latestDetails.adminRemark || '',
        income: latestDetails.monthlyIncome,
        duration: latestDetails.duration,
        hours: latestDetails.hours,
        rating: latestDetails.rating
      },
      dues: (latestDetails.dues || []).map(due => ({
        title: due.title,
        amount: due.amount,
        dueDate: due.dueDate,
        organization: due.organization,
        status: due.isLate ? `Late (${due.daysLate} days)` : 'On time'
      })),
      activeDetails: activeDetailsFormatted,
      predictionData: predictionData
    });

  } catch (error) {
    console.error('Error fetching details:', error);
    res.status(500).json({ error: 'Server error while fetching details' });
  }
});

// ================= AI AGENTS =================

const AGENT_API_URL = process.env.AGENT_API_URL || 'http://localhost:5001';
const AGENT_TIMEOUT_MS = 5 * 60 * 1000; // LLM analysis can take a while (includes a possible retry)

class AgentError extends Error {
  constructor(message, status, code = 'agent_error', { retryable = false, retryAfter = null } = {}) {
    super(message);
    Object.assign(this, { status, code, retryable, retryAfter });
  }
}

// Statuses from the agent service that are meaningful to pass on unchanged:
// 422 insufficient data / refused, 429 rate limited, 503 AI unavailable.
const PASS_THROUGH_STATUSES = new Set([422, 429, 503]);
// Configuration problems: the reason goes to the server log, users get a plain message.
const CONFIG_ERROR_CODES = new Set(['llm_not_configured', 'llm_auth_failed', 'llm_request_rejected', 'invalid_input', 'agent_error']);

function sendAgentError(res, error) {
  if (error.retryAfter) res.set('Retry-After', error.retryAfter);
  const message = CONFIG_ERROR_CODES.has(error.code)
    ? 'AI analysis is temporarily unavailable. Please try again later.'
    : error.message;
  return res.status(error.status).json({ error: message, code: error.code, retryable: error.retryable });
}

// Calls the Flask agent service: POST /agents/<name> or /workflows/<name>.
async function callAgentService(path, payload, { timeoutMs = AGENT_TIMEOUT_MS, isValid = (d) => !!d.meta } = {}) {
  let response;
  try {
    response = await fetch(`${AGENT_API_URL}${path}`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...(process.env.AGENT_SERVICE_KEY ? { 'X-Agent-Key': process.env.AGENT_SERVICE_KEY } : {}),
      },
      body: JSON.stringify(payload),
      signal: AbortSignal.timeout(timeoutMs),
    });
  } catch (err) {
    console.error(`Agent service ${path} unreachable:`, err.message);
    const timedOut = err.name === 'TimeoutError';
    throw new AgentError(
      timedOut ? 'AI analysis took too long. Please try again.' : 'AI analysis service is unavailable. Please try again later.',
      timedOut ? 504 : 503, timedOut ? 'agent_timeout' : 'agent_unreachable', { retryable: true }
    );
  }
  const data = await response.json().catch(() => null);
  if (!response.ok || !data || !isValid(data)) {
    console.error(`Agent service ${path} error:`, response.status, data);
    throw new AgentError(
      (data && data.error) || 'AI analysis failed',
      PASS_THROUGH_STATUSES.has(response.status) ? response.status : 502,
      (data && data.code) || 'agent_error',
      { retryable: !!(data && data.retryable), retryAfter: response.headers.get('retry-after') }
    );
  }
  return data;
}

const runAgent = (agentName, payload) => callAgentService(`/agents/${agentName}`, payload);

// Identical AI requests already in progress share one run, so two admins
// opening the same application at once don't pay for every LLM call twice.
const inFlight = new Map();
function singleFlight(key, fn) {
  if (inFlight.has(key)) return inFlight.get(key);
  const run = (async () => {
    try { return await fn(); } finally { inFlight.delete(key); }
  })();
  inFlight.set(key, run);
  return run;
}

// Returns an agent's cached result for a submission (detail.aiAnalysis[cacheKey]),
// or runs the agent and caches it. Failures are never cached, so the next
// request tries again.
async function getCachedAgentResult(detail, cacheKey, agentName, buildPayload, refresh = false) {
  const cached = detail.aiAnalysis && detail.aiAnalysis[cacheKey];
  if (cached && !refresh) {
    return { analysis: cached, cached: true };
  }
  return singleFlight(`agent:${cacheKey}:${detail._id}:${refresh}`,
    () => runAndCacheAgent(detail, cacheKey, agentName, buildPayload));
}

async function runAndCacheAgent(detail, cacheKey, agentName, buildPayload) {
  const analysis = await runAgent(agentName, await buildPayload());
  await Detail.updateOne({ _id: detail._id }, { $set: { [`aiAnalysis.${cacheKey}`]: analysis } });
  return { analysis, cached: false };
}

function getFinancialAnalysis(detail, platform, refresh = false) {
  return getCachedAgentResult(detail, 'financial', 'financial-analysis',
    () => buildFinancialProfile(detail, platform), refresh);
}

const HISTORY_LIMIT = 10;

// The same applicant's submissions made BEFORE this one, most recent first.
// Using only earlier submissions means results for a submission never go
// stale, so they can be cached.
function getEarlierSubmissions(detail) {
  return Detail.find({ user: detail.user._id, dateToday: { $lt: detail.dateToday } })
    .sort({ dateToday: -1 })
    .limit(HISTORY_LIMIT)
    .lean();
}

function getFraudCheck(detail, refresh = false, history = null) {
  return getCachedAgentResult(detail, 'fraud', 'fraud-detection', async () =>
    buildFraudProfile(detail, detail.user.platform, history || await getEarlierSubmissions(detail)), refresh);
}

// ---- Credit-assessment workflow (API/workflows/credit_assessment) ----
// A LangGraph workflow on the agent service runs the financial analysis, fraud
// check and model credit score in parallel, then the credit risk assessment on
// their outputs. We pass in cached outputs so unchanged steps are reused, and
// store whatever it newly generated.

const WORKFLOW_TIMEOUT_MS = 10 * 60 * 1000;
const STEP_CACHE_KEYS = {
  financial_analysis: 'financial', fraud_check: 'fraud', fraud_investigation: 'fraudInvestigation', credit_risk: 'creditRisk',
  recommendation: 'recommendation',
};

function runCreditAssessment(detail, refresh = []) {
  return singleFlight(`workflow:${detail._id}:${[...refresh].sort().join(',')}`,
    () => executeCreditAssessment(detail, refresh));
}

async function executeCreditAssessment(detail, refresh) {
  const history = await getEarlierSubmissions(detail);
  const cached = {};
  for (const [step, key] of Object.entries(STEP_CACHE_KEYS)) {
    if (detail.aiAnalysis && detail.aiAnalysis[key]) cached[step] = detail.aiAnalysis[key];
  }
  const result = await callAgentService('/workflows/credit-assessment',
    buildWorkflowInput(detail, detail.user.platform, history, cached, refresh),
    { timeoutMs: WORKFLOW_TIMEOUT_MS, isValid: (d) => !!(d.report && d.steps) });

  // Cache newly generated outputs. Credit risk assessments and reports are
  // cached only when all their inputs were available, so an incomplete one is
  // redone next time (and never replaces an earlier complete one).
  const updates = {};
  for (const [step, key] of Object.entries(STEP_CACHE_KEYS)) {
    const s = result.steps[step];
    if (s && s.status === 'generated' && (!['credit_risk', 'recommendation'].includes(step) || s.complete)) {
      updates[`aiAnalysis.${key}`] = s.output;
    }
  }
  // Where the workflow routed this submission, for the admin request list.
  const review = result.report.review;
  updates['aiAnalysis.review'] = {
    required: review.required, status: review.status, priority: review.priority,
    reasons: review.reasons, updatedAt: new Date().toISOString(),
  };
  // How the latest run went (statuses only, no outputs), for the applicant's
  // read-only progress view.
  updates['aiAnalysis.workflow'] = {
    outcome: result.report.outcome,
    complete: result.report.complete,
    steps: Object.fromEntries(Object.entries(result.steps).map(([name, s]) => [name, {
      status: s.status, reason: s.reason || null, error: s.error ? s.error.code : null,
    }])),
    updatedAt: new Date().toISOString(),
  };
  await Detail.updateOne({ _id: detail._id }, { $set: updates });
  // Configuration problems (e.g. missing Groq key) stay in the server log.
  for (const s of Object.values(result.steps)) {
    if (s.error && CONFIG_ERROR_CODES.has(s.error.code)) {
      console.error('Workflow step error:', s.error);
      s.error.message = 'AI analysis is temporarily unavailable.';
    }
  }
  return result;
}

// ---- Applicant view of the AI assessment ----
// Read-only (never starts AI calls) and deliberately limited: applicants see
// which steps ran and whether a person will review their application, but
// never fraud findings, suspicion levels or the reasons for a review. The fraud
// investigation step is left out entirely: it only runs when something was
// flagged, so even its status would reveal that.

const APPLICANT_STEPS = [
  // `source` is the internal workflow step and is never sent; `id` is the neutral public name.
  { source: 'financial_analysis', id: 'financial', label: 'Financial analysis', description: 'Looks at your income, dues, payment history and work.' },
  { source: 'fraud_check', id: 'consistency', label: 'Consistency check', description: 'Checks that the details you submitted are consistent.' },
  { source: 'ml_score', id: 'score', label: 'Credit score model', description: 'Our machine-learning model calculates your credit score.' },
  { source: 'credit_risk', id: 'repayment', label: 'Repayment capacity assessment', description: 'Assesses how comfortably you could repay new credit.' },
  { source: 'recommendation', id: 'report', label: 'Final report', description: 'Combines everything into one assessment.' },
];

function applicantStepStatus(step) {
  if (!step) return 'pending';
  if (step.status === 'generated' || step.status === 'reused') return 'completed';
  if (step.status === 'skipped' && !step.error && (step.reason || '').startsWith('Not needed')) return 'not_needed';
  if (step.status === 'skipped' && !step.error) return 'not_run';
  return 'unavailable';
}

app.get('/assessment-status', isloggedin, async (req, res) => {
  try {
    const latest = await Detail.findOne({ user: req.user._id }).sort({ dateToday: -1 }).lean();
    if (!latest) {
      return res.status(404).json({ error: 'No financial details found' });
    }
    const status = latest.verified || 'pending';
    const ai = latest.aiAnalysis || {};
    const wf = ai.workflow;
    if (!wf) {
      return res.status(200).json({ status, started: false, steps: APPLICANT_STEPS.map(({ source, ...s }) => ({ ...s, status: 'pending' })) });
    }
    const body = {
      status,
      started: true,
      updatedAt: wf.updatedAt,
      steps: APPLICANT_STEPS.map(({ source, ...s }) => ({ ...s, status: applicantStepStatus(wf.steps[source]) })),
      humanReview: {
        required: !!(ai.review && ai.review.required),
        message: ai.review && ai.review.required
          ? 'A member of our team will review your application personally before a decision is made.'
          : 'Our automated checks are complete. Your application is ready for a decision.',
      },
    };
    // Personal insights only once an admin has accepted the details (as for the credit score).
    if (status === 'accepted') {
      const fin = ai.financial && ai.financial.insights;
      const rec = ai.recommendation && ai.recommendation.report;
      body.insights = {
        summary: fin ? fin.summary : null,
        keyObservations: fin ? fin.key_observations.map(o => ({ observation: o.observation, explanation: o.explanation, impact: o.impact })) : [],
        recommendations: [
          ...(rec ? rec.recommendations_for_applicant : []),
          ...(fin && !rec ? fin.recommendations : []),
        ].map(r => ({ action: r.action, rationale: r.rationale, priority: r.priority })),
      };
    }
    res.status(200).json(body);
  } catch (error) {
    console.error('Error in /assessment-status:', error);
    res.status(500).json({ error: 'Server error while loading assessment status' });
  }
});

// Applicant: insights on their latest submission, once an admin has accepted it
// (the same rule that gates the credit score).
app.get('/analysis', isloggedin, async (req, res) => {
  try {
    const latest = await Detail.findOne({ user: req.user._id }).sort({ dateToday: -1 }).lean();
    if (!latest) {
      return res.status(404).json({ error: 'No financial details found' });
    }
    const status = latest.verified || 'pending';
    if (status !== 'accepted') {
      return res.status(409).json({ error: 'Financial insights are available once your details are verified.', status });
    }
    const { analysis, cached } = await getFinancialAnalysis(latest, req.user.platform);
    res.status(200).json({ status, cached, analysis });
  } catch (error) {
    if (error instanceof AgentError) return sendAgentError(res, error);
    console.error('Error in /analysis:', error);
    res.status(500).json({ error: 'Server error while generating analysis' });
  }
});

// ================= ADMIN ENDPOINTS =================

// 1. Admin Login / Password Verification (Supports 4 Admins from .env)
app.post('/verifypassword', (req, res) => {
  const { adminId, password } = req.body;

  if (!adminId || !password) {
    return res.status(400).json({ success: false, message: 'Admin ID and Password are required' });
  }

  // Load 4 Admin credentials from .env
  const validAdmins = [
    { id: process.env.ADMIN_1_ID, pass: process.env.ADMIN_1_PASS },
    { id: process.env.ADMIN_2_ID, pass: process.env.ADMIN_2_PASS },
    { id: process.env.ADMIN_3_ID, pass: process.env.ADMIN_3_PASS },
    { id: process.env.ADMIN_4_ID, pass: process.env.ADMIN_4_PASS },
  ];

  const inputId = String(adminId).trim();
  const inputPass = String(password).trim();

  // Constant-time comparison so response timing doesn't leak how much matched
  const safeEqual = (a, b) => crypto.timingSafeEqual(
    crypto.createHash('sha256').update(String(a)).digest(),
    crypto.createHash('sha256').update(String(b)).digest()
  );

  // Find if any admin pair matches both ID and password
  const matchedAdmin = validAdmins.find(admin => {
    if (!admin.id || !admin.pass) return false;
    const idMatches = safeEqual(admin.id, inputId);
    const passMatches = safeEqual(admin.pass, inputPass); // always compared, even if the ID differs
    return idMatches && passMatches;
  });

  if (matchedAdmin) {
    // Signed, expiring admin session; required by every /admin/* endpoint
    return res
      .status(200)
      .cookie(ADMIN_COOKIE, genAdminToken(matchedAdmin.id), { httpOnly: true, sameSite: 'lax', secure: SECURE_COOKIES, maxAge: ADMIN_SESSION_MS })
      .json({ success: true, message: 'Admin authenticated successfully' });
  } else {
    return res.status(401).json({ success: false, message: 'Invalid Admin ID or Password' });
  }
});

app.post('/admin/logout', (req, res) => {
  res.clearCookie(ADMIN_COOKIE);
  res.status(200).json({ success: true });
});

// 2. Admin Get All Verification Requests with Proof Documents
app.get('/admin/requests', isAdmin, async (req, res) => {
  try {
    const requests = await Detail.find()
      .populate('user', 'firstName lastName email platform mobileNo aadhar')
      .sort({ dateToday: -1 })
      .lean();

    const formattedRequests = requests.map(reqItem => ({
      _id: reqItem._id,
      user: reqItem.user ? {
        name: `${reqItem.user.firstName} ${reqItem.user.lastName}`,
        email: reqItem.user.email,
        platform: reqItem.user.platform,
        phone: reqItem.user.mobileNo,
        aadhar: reqItem.user.aadhar ? String(reqItem.user.aadhar) : 'N/A'
      } : { name: 'Unknown User', email: 'N/A', platform: 'N/A', phone: 'N/A', aadhar: 'N/A' },
      monthlyIncome: reqItem.monthlyIncome,
      duration: reqItem.duration,
      hours: reqItem.hours,
      rating: reqItem.rating,
      dues: reqItem.dues || [],
      documents: reqItem.documents || {},
      status: reqItem.verified || 'pending',
      adminRemark: reqItem.adminRemark || '',
      dateToday: reqItem.dateToday,
      // Latest AI routing outcome, if the assessment workflow has run: lets the
      // admin see which applications need human review and how urgently.
      aiReview: reqItem.aiAnalysis && reqItem.aiAnalysis.review
        ? { required: reqItem.aiAnalysis.review.required, status: reqItem.aiAnalysis.review.status,
            priority: reqItem.aiAnalysis.review.priority }
        : null
    }));

    res.status(200).json({ requests: formattedRequests });
  } catch (error) {
    console.error('Admin requests error:', error);
    res.status(500).json({ error: 'Failed to fetch verification requests' });
  }
});

// Admin: AI financial analysis of any submission, to support the review.
// ?refresh=true regenerates it instead of using the cached copy.
app.get('/admin/requests/:detailId/analysis', isAdmin, async (req, res) => {
  try {
    const { detailId } = req.params;
    if (!mongoose.isValidObjectId(detailId)) {
      return res.status(400).json({ error: 'Invalid submission id' });
    }
    const detail = await Detail.findById(detailId).populate('user', 'platform').lean();
    if (!detail) {
      return res.status(404).json({ error: 'Submission record not found' });
    }
    const { analysis, cached } = await getFinancialAnalysis(
      detail, detail.user && detail.user.platform, req.query.refresh === 'true'
    );
    res.status(200).json({ status: detail.verified || 'pending', cached, analysis });
  } catch (error) {
    if (error instanceof AgentError) return sendAgentError(res, error);
    console.error('Error in admin analysis:', error);
    res.status(500).json({ error: 'Server error while generating analysis' });
  }
});

// Admin only: AI fraud check of a submission. Never exposed to applicants.
// ?refresh=true regenerates it instead of using the cached copy.
app.get('/admin/requests/:detailId/fraud-check', isAdmin, async (req, res) => {
  try {
    const { detailId } = req.params;
    if (!mongoose.isValidObjectId(detailId)) {
      return res.status(400).json({ error: 'Invalid submission id' });
    }
    const detail = await Detail.findById(detailId).populate('user', 'platform').lean();
    if (!detail) {
      return res.status(404).json({ error: 'Submission record not found' });
    }
    if (!detail.user) {
      return res.status(409).json({ error: 'The applicant for this submission no longer exists' });
    }
    const { analysis, cached } = await getFraudCheck(detail, req.query.refresh === 'true');
    res.status(200).json({ status: detail.verified || 'pending', cached, analysis });
  } catch (error) {
    if (error instanceof AgentError) return sendAgentError(res, error);
    console.error('Error in fraud check:', error);
    res.status(500).json({ error: 'Server error while running fraud check' });
  }
});

// Loads a submission with its applicant's platform for the admin AI endpoints,
// or sends the error response and returns null.
async function loadDetailForAdmin(req, res) {
  const { detailId } = req.params;
  if (!mongoose.isValidObjectId(detailId)) {
    res.status(400).json({ error: 'Invalid submission id' });
    return null;
  }
  const detail = await Detail.findById(detailId).populate('user', 'platform').lean();
  if (!detail) {
    res.status(404).json({ error: 'Submission record not found' });
    return null;
  }
  if (!detail.user) {
    res.status(409).json({ error: 'The applicant for this submission no longer exists' });
    return null;
  }
  return detail;
}

// Admin only: the full credit-assessment workflow for a submission: every
// step's output, status and errors, plus a combined overview saying whether
// human review is needed and why. ?refresh=all, or a comma-separated list of
// financial_analysis, fraud_check, credit_risk, regenerates those steps.
app.get('/admin/requests/:detailId/assessment', isAdmin, async (req, res) => {
  try {
    const raw = String(req.query.refresh || '');
    const refresh = raw === 'all' ? Object.keys(STEP_CACHE_KEYS) : raw.split(',').map(x => x.trim()).filter(Boolean);
    const unknown = refresh.filter(x => !STEP_CACHE_KEYS[x]);
    if (unknown.length) {
      return res.status(400).json({ error: `Unknown step(s) to refresh: ${unknown.join(', ')}` });
    }
    const detail = await loadDetailForAdmin(req, res);
    if (!detail) return;
    const { steps, report } = await runCreditAssessment(detail, refresh);
    res.status(200).json({ status: detail.verified || 'pending', report, steps });
  } catch (error) {
    if (error instanceof AgentError) return sendAgentError(res, error);
    console.error('Error in assessment workflow:', error);
    res.status(500).json({ error: 'Server error while running the assessment' });
  }
});

// Admin only: just the credit risk assessment from the workflow (it runs the
// financial analysis, fraud check and model score first, reusing cached
// outputs). ?refresh=true regenerates the credit risk assessment.
app.get('/admin/requests/:detailId/credit-risk', isAdmin, async (req, res) => {
  try {
    const detail = await loadDetailForAdmin(req, res);
    if (!detail) return;
    const { steps, report } = await runCreditAssessment(detail, req.query.refresh === 'true' ? ['credit_risk'] : []);
    const step = steps.credit_risk;
    if (step.status === 'skipped' && !step.error) {
      // Not an error: the workflow sent this application to human review
      // (e.g. confirmed fraud concerns) before assessing credit risk.
      return res.status(200).json({
        status: detail.verified || 'pending', routed_to_human_review: true, reason: step.reason,
        review: report.review, analysis: null,
      });
    }
    if (step.status === 'failed' || step.status === 'skipped') {
      const e = step.error;
      return sendAgentError(res, new AgentError(e.message, PASS_THROUGH_STATUSES.has(e.http_status) ? e.http_status : 502,
        e.code, { retryable: e.retryable }));
    }
    res.status(200).json({
      status: detail.verified || 'pending', cached: step.status === 'reused', complete: !!step.complete, analysis: step.output,
    });
  } catch (error) {
    if (error instanceof AgentError) return sendAgentError(res, error);
    console.error('Error in credit risk:', error);
    res.status(500).json({ error: 'Server error while assessing credit risk' });
  }
});

// Admin only: the final credit assessment report from the Recommendation Agent:
// strengths, weaknesses, risks and recommendations, combining every agent's
// findings. `credit_score` is the Random Forest model's prediction, attached
// unchanged; no AI-generated score exists. ?refresh=true regenerates the report.
app.get('/admin/requests/:detailId/report', isAdmin, async (req, res) => {
  try {
    const detail = await loadDetailForAdmin(req, res);
    if (!detail) return;
    const { steps, report } = await runCreditAssessment(detail, req.query.refresh === 'true' ? ['recommendation'] : []);
    const step = steps.recommendation;
    if (step.status === 'failed' || step.status === 'skipped') {
      const e = step.error || { message: 'Report could not be produced', code: 'agent_error' };
      return sendAgentError(res, new AgentError(e.message, PASS_THROUGH_STATUSES.has(e.http_status) ? e.http_status : 502,
        e.code, { retryable: !!e.retryable }));
    }
    res.status(200).json({
      status: detail.verified || 'pending',
      cached: step.status === 'reused',
      outcome: report.outcome,
      credit_score: step.output.credit_score,
      report: step.output.report,
      key_figures: step.output.key_figures,
      review: report.review,
      warnings: step.output.warnings,
      components_used: step.output.components_used,
      generated_at: step.output.meta.generated_at,
    });
  } catch (error) {
    if (error instanceof AgentError) return sendAgentError(res, error);
    console.error('Error in assessment report:', error);
    res.status(500).json({ error: 'Server error while producing the report' });
  }
});

// 3. Admin Accept/Reject Applicant with Remarks
app.put('/admin/verify/:detailId', isAdmin, async (req, res) => {
  try {
    const { detailId } = req.params;
    const { status, remark } = req.body; // status: 'accepted' or 'rejected'

    if (!['accepted', 'rejected', 'pending'].includes(status)) {
      return res.status(400).json({ error: 'Invalid status provided' });
    }
    if (!mongoose.isValidObjectId(detailId)) {
      return res.status(400).json({ error: 'Invalid submission id' });
    }
    if (status === 'rejected' && !String(remark || '').trim()) {
      return res.status(400).json({ error: 'A remark is required when rejecting' });
    }

    const updatedDetail = await Detail.findByIdAndUpdate(
      detailId,
      {
        verified: status,
        adminRemark: remark || ''
      },
      { new: true }
    );

    if (!updatedDetail) {
      return res.status(404).json({ error: 'Submission record not found' });
    }

    res.status(200).json({ success: true, message: `Applicant ${status} successfully`, detail: updatedDetail });
  } catch (error) {
    console.error('Error updating verification status:', error);
    res.status(500).json({ error: 'Server error while updating status' });
  }
});

// Credit-score model (score page). The browser calls this server, which
// forwards to the AI service, so the frontend never needs the AI service's address.
app.post('/predict', async (req, res) => {
  try {
    const r = await fetch(`${AGENT_API_URL}/predict`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(req.body), signal: AbortSignal.timeout(60000),
    });
    res.status(r.status).json(await r.json());
  } catch (err) {
    console.error('Score service unreachable:', err.message);
    res.status(503).json({ error: 'Credit score service is unavailable. Please try again later.' });
  }
});

// Production: serve the built React app from this server (same address as the
// API, so login cookies just work). Any unknown GET page falls back to index.html.
const FRONTEND_BUILD = path.join(__dirname, '..', 'credchain-frontend', 'build');
if (fs.existsSync(FRONTEND_BUILD)) {
  app.use(express.static(FRONTEND_BUILD));
  app.use((req, res, next) => {
    if (req.method !== 'GET' || !req.accepts('html')) return next();
    res.sendFile(path.join(FRONTEND_BUILD, 'index.html'));
  });
}

const PORT = process.env.PORT || 5000;
app.listen(PORT,()=>{
    console.log(`connected to ${PORT}`)
});