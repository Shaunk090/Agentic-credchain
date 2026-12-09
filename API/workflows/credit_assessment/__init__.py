from .graph import WORKFLOW_NAME, WORKFLOW_VERSION, run

DESCRIPTION = ("Runs the financial analysis, fraud check and model credit score in parallel, then routes "
               "by what they find: fraud findings trigger an investigation, serious concerns go straight to "
               "human review, otherwise credit risk is assessed and any uncertainty is sent for human review.")
