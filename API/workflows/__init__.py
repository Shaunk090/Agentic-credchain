"""CredChain workflows: LangGraph graphs that orchestrate several agents.

Each workflow is a package exposing WORKFLOW_NAME, WORKFLOW_VERSION,
DESCRIPTION and run(payload) -> dict. Register it here and it is served at
POST /workflows/<name>.
"""
from . import credit_assessment

WORKFLOWS = {
    credit_assessment.WORKFLOW_NAME: credit_assessment,
}
