"""CredChain AI agents.

Each agent is a package exposing AGENT_NAME, AGENT_VERSION, DESCRIPTION and
run(payload) -> dict. Register new agents in AGENTS and they are served
automatically at POST /agents/<name>.
"""
from . import credit_risk, financial_analysis, fraud_detection, fraud_investigation, recommendation

AGENTS = {
    financial_analysis.AGENT_NAME: financial_analysis,
    fraud_detection.AGENT_NAME: fraud_detection,
    fraud_investigation.AGENT_NAME: fraud_investigation,
    credit_risk.AGENT_NAME: credit_risk,
    recommendation.AGENT_NAME: recommendation,
}
