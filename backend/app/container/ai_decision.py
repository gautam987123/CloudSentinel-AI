import json
import ollama

MODEL_NAME = "llama3.2"

ALLOWED_ACTIONS = [
    "restart_container",
    "restart_http_service",
    "no_action"
]


def get_recovery_decision(
    container_name,
    health_status,
    error,
    container_status="RUNNING"
):
    if (
        container_status.upper() == "RUNNING"
        and health_status.upper() == "HEALTHY"
    ):
        return {"action": "no_action", "status": "success"}

    prompt = f"""
You are CloudSentinel, a container recovery AI.

Container: {container_name}
Container status: {container_status}
HTTP health: {health_status}
Error: {error}

Choose exactly one action:
- restart_container: container is STOPPED.
- restart_http_service: container is RUNNING but HTTP is DOWN.
- no_action: no recovery is appropriate.

Return only JSON.
"""

    try:
        response = ollama.generate(
            model=MODEL_NAME,
            prompt=prompt,
            format="json",
            options={"temperature": 0}
        )

        result = json.loads(response["response"])
        action = result.get("action")

        if action not in ALLOWED_ACTIONS:
            return {"action": "no_action", "status": "rejected"}

        return {"action": action, "status": "success"}

    except Exception as error:
        return {
            "action": "no_action",
            "status": "error",
            "message": str(error)
        }
