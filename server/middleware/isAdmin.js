const jwt = require('jsonwebtoken');

const ADMIN_COOKIE = 'adminToken';
const ADMIN_SESSION_MS = 8 * 60 * 60 * 1000; // 8 hours

const genAdminToken = (adminId) =>
  jwt.sign({ role: 'admin', adminId }, process.env.KEY, { expiresIn: ADMIN_SESSION_MS / 1000 });

// Only requests carrying a valid admin token (set by POST /verifypassword)
// may reach admin endpoints.
const isAdmin = (req, res, next) => {
  const token = req.cookies && req.cookies[ADMIN_COOKIE];
  if (!token) {
    return res.status(401).json({ error: 'Admin login required' });
  }
  try {
    const data = jwt.verify(token, process.env.KEY);
    if (data.role !== 'admin') {
      return res.status(403).json({ error: 'Admin access only' });
    }
    req.admin = { id: data.adminId };
    next();
  } catch (err) {
    return res.status(401).json({ error: 'Admin session expired. Please log in again.' });
  }
};

module.exports = { isAdmin, genAdminToken, ADMIN_COOKIE, ADMIN_SESSION_MS };
