import subprocess
import time

from backend.app.database.database import (
    save_remediation,
    update_remediation_status,
)

from backend.app.container.ai_decision import get_recovery_decision


CONTAINER_NAME = "cs-server-01"

HTTP_COMMAND = [
    "httpd",
    "-f",
    "-p",
    "8080",
    "-h",
    "/var/www/localhost/htdocs",
]

ALLOWED_ACTIONS = {
    "restart_container",
    "restart_http_service",
}


def run_podman(args):
    return subprocess.run(
        ["podman", *args],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )


def check_container_exists():
    result = run_podman(["inspect", CONTAINER_NAME])
    return result.returncode == 0


def get_container_status():
    result = run_podman([
        "inspect",
        "--format",
        "{{.State.Running}}",
        CONTAINER_NAME,
    ])

    if result.returncode != 0:
        return "UNKNOWN"

    return "RUNNING" if result.stdout.strip().lower() == "true" else "STOPPED"


def check_container_health():
    if get_container_status() != "RUNNING":
        return False

    result = run_podman([
        "exec",
        CONTAINER_NAME,
        "wget",
        "-T", "3",
        "-qO-",
        "http://127.0.0.1:8080",
    ])

    return (
        result.returncode == 0
        and "CloudSentinel Server 01 - HEALTHY" in result.stdout
    )


def start_http_service():
    result = run_podman([
        "exec",
        "-d",
        CONTAINER_NAME,
        *HTTP_COMMAND,
    ])

    if result.returncode != 0:
        return {
            "status": "error",
            "message": result.stderr or "HTTP service failed to start",
        }

    return {"status": "executed", "message": "HTTP service start requested"}


def execute_container_remediation(action):

    if action not in ALLOWED_ACTIONS:
        return {
            "status": "rejected",
            "message": "Action not allowed",
        }

    if not check_container_exists():
        return {
            "status": "error",
            "message": "Container not found",
        }

    if action == "restart_container":

        result = run_podman(["start", CONTAINER_NAME])

        if result.returncode != 0:
            return {
                "status": "error",
                "message": result.stderr,
            }

        # Wait for the container to become running.
        for _ in range(10):
            if get_container_status() == "RUNNING":
                break
            time.sleep(1)
        else:
            return {
                "status": "error",
                "message": "Container did not start",
            }

        # The HTTP service must also be started.
        time.sleep(2)
        return start_http_service()

    if action == "restart_http_service":

        if get_container_status() != "RUNNING":
            return {
                "status": "error",
                "message": "Container is not running",
            }

        return start_http_service()


def automatic_container_recovery():

    if not check_container_exists():
        return {
            "status": "error",
            "message": "Container not found",
        }

    # 1. Detect container state.
    container_status = get_container_status()

    if container_status == "UNKNOWN":
        return {
            "status": "error",
            "message": "Unable to determine container state",
        }

    # 2. Check HTTP health only when the container is running.
    healthy = (
        check_container_health()
        if container_status == "RUNNING"
        else False
    )

    health_status = "HEALTHY" if healthy else "DOWN"

    error = (
        "No errors"
        if healthy
        else (
            "Container is stopped"
            if container_status == "STOPPED"
            else "HTTP connection refused"
        )
    )

    print(
        f"[DETECTION] Container: {container_status}, "
        f"HTTP: {health_status}"
    )

    # 3. Ask local AI for a recovery decision.
    decision = get_recovery_decision(
        CONTAINER_NAME,
        health_status,
        error,
        container_status,
    )

    print("[AI DECISION]", decision)

    if decision["status"] != "success":
        return decision

    action = decision["action"]

    if action == "no_action":
        return {
            "status": "healthy" if healthy else "no_action",
            "message": "No recovery action selected",
            "ai_decision": action,
        }

    # 4. Validate action.
    if action not in ALLOWED_ACTIONS:
        return {
            "status": "rejected",
            "message": "AI selected an unauthorized action",
        }

    # 5. Record recovery attempt.
    remediation_id = save_remediation(
        CONTAINER_NAME,
        "http",
        "CRITICAL",
        action,
        "PENDING",
        "AI recommended container recovery",
    )

    # 6. Execute recovery.
    result = execute_container_remediation(action)

    if result["status"] != "executed":
        update_remediation_status(
            remediation_id,
            "FAILED",
            result["message"],
        )
        return result

    # 7. Verify recovery.
    for _ in range(10):
        time.sleep(2)

        if check_container_health():
            update_remediation_status(
                remediation_id,
                "VERIFIED",
                "Container and HTTP service successfully recovered",
            )

            return {
                "status": "recovered",
                "ai_decision": action,
                "message": "Container and HTTP service recovered and verified",
                "remediation_id": remediation_id,
            }

    update_remediation_status(
        remediation_id,
        "UNVERIFIED",
        "Recovery executed but HTTP health check failed",
    )

    return {
        "status": "unverified",
        "message": "Recovery could not be verified",
        "remediation_id": remediation_id,
    }
