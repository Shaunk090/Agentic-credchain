// models/Details.js
const mongoose = require('mongoose');

const detailsSchema = new mongoose.Schema({
  monthlyIncome: { type: Number, required: true },
  dues: [
    {
      title: { type: String, required: true },
      dueDate: { type: Date, required: true },
      amount: { type: Number, required: true },
      organization: { type: String, required: true },
      isLate: { type: Boolean, required: true },
      daysLate: { type: Number, default: 0 }
    }
  ],
  rating: { type: Number, required: true, min: 0, max: 5 },
  duration: { type: Number, required: true },
  hours: { type: Number, required: true },
  documents: {
    dueCertificates: String,
    ratingsImage: String,
    joiningCertificate: String,
    weeklyWorkHoursPdf: String,
    bankStatement: String
  },
  verified: {
    type: String,
    enum: ["pending", "accepted", "rejected", "non"],
    default: "pending"
  },
  adminRemark: {
    type: String,
    default: ""
  },
  // Cached AI agent results for this submission, keyed by agent
  // (e.g. aiAnalysis.financial). A submission never changes once saved,
  // so a cached analysis stays valid.
  aiAnalysis: {
    type: mongoose.Schema.Types.Mixed,
    default: {}
  },
  user: { type: mongoose.Schema.Types.ObjectId, ref: "user", required: true },
  dateToday: {
    type: Date,
    default: Date.now
  }
});

module.exports = mongoose.model("Detail", detailsSchema);
