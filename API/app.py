import hmac
import logging
import os
from flask import Flask, request, jsonify
from flask_cors import CORS
from pydantic import ValidationError

import scoring
from agents import AGENTS
from agents.errors import AgentError
from workflows import WORKFLOWS

logging.basicConfig(level=logging.INFO)
app = Flask(__name__)
# Browsers call /predict directly from the frontend. Agent and workflow
# endpoints are for the CredChain server only, so they get no cross-origin access.
CORS(app, resources={r"/predict": {}, r"/train": {}})


@app.route("/predict", methods=["POST"])
def predict():
    try:
        if not scoring.ensure_model():
            return jsonify({"error": "Model could not be trained"}), 500

        row, error = scoring.validate_features(request.get_json(silent=True))
        if error:
            return jsonify({"error": error}), 400

        return jsonify({"prediction": scoring.predict_row(row)})

    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/train", methods=["POST"])
def train_endpoint():
    success = scoring.retrain()
    return jsonify({"success": success}), 200 if success else 500


# ================= AI AGENTS =================

def _agent_caller_allowed():
    """Agent calls can cost money, so only the CredChain server may make them:
    it must send AGENT_SERVICE_KEY, or (if no key is configured) call from localhost."""
    key = os.getenv("AGENT_SERVICE_KEY", "")
    if key:
        return hmac.compare_digest(request.headers.get("X-Agent-Key", ""), key)
    return request.remote_addr in ("127.0.0.1", "::1")


@app.route("/agents", methods=["GET"])
def list_agents():
    return jsonify({"agents": [
        {"name": name, "version": a.AGENT_VERSION, "description": a.DESCRIPTION}
        for name, a in AGENTS.items()
    ]})


def _serve(registry, kind, name):
    """Run an agent or workflow from `registry` on the request's JSON body."""
    if not _agent_caller_allowed():
        return jsonify({"error": f"Not allowed to call {kind}s"}), 403
    target = registry.get(name)
    if target is None:
        return jsonify({"error": f"Unknown {kind} '{name}'"}), 404

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "Request body must be a JSON object"}), 400
    try:
        return jsonify(target.run(payload))
    except ValidationError as e:
        return jsonify({"error": "Invalid input", "code": "invalid_input",
                        "details": e.errors(include_url=False, include_input=False)}), 400
    except AgentError as e:
        app.logger.warning("%s %s: %s (%s)", kind.capitalize(), name, e.message, e.code)
        headers = {"Retry-After": e.retry_after} if e.retry_after else {}
        return jsonify(e.to_dict()), e.status, headers
    except Exception:
        app.logger.exception("%s %s failed", kind.capitalize(), name)
        return jsonify({"error": f"{kind.capitalize()} failed", "code": "agent_error", "retryable": False}), 500


@app.route("/agents/<name>", methods=["POST"])
def run_agent(name):
    return _serve(AGENTS, "agent", name)


@app.route("/workflows", methods=["GET"])
def list_workflows():
    return jsonify({"workflows": [
        {"name": name, "version": w.WORKFLOW_VERSION, "description": w.DESCRIPTION}
        for name, w in WORKFLOWS.items()
    ]})


@app.route("/workflows/<name>", methods=["POST"])
def run_workflow(name):
    return _serve(WORKFLOWS, "workflow", name)


if __name__ == "__main__":
    scoring.ensure_model()  # train on first start so /predict works immediately
    app.run(host="0.0.0.0", port=5001)
