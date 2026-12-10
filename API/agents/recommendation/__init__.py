from .graph import AGENT_NAME, AGENT_VERSION, run

DESCRIPTION = ("Uses an LLM (Groq) to combine every component's output into the final credit assessment report: "
               "strengths, weaknesses, risks and recommendations. The credit score is the Random Forest "
               "model's prediction, attached unchanged; the LLM never produces a score.")
