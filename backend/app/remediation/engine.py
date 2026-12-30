from datetime import datetime, timezone

from backend.app.database.database import (
    save_remediation,
    update_remediation_status,
)

# Only predefined simulator actions are allowed.
ALLOWED_ACTIONS = {
    "cpu": {
        "WARNING": "stop_cpu_runaway",
        "CRITICAL": "stop_cpu_runaway",
    },
    "memory": {
        "WARNING": "stop_memory_leak",
        "CRITICAL": "stop_memory_leak",
    },
    "disk": {
        "WARNING": "stop_disk_fill",
        "CRITICAL": "stop_disk_fill",
    },
}

FAULT_ACTIONS = {
    "stop_cpu_runaway": "cpu_runaway",
    "stop_memory_leak": "memory_leak",
    "stop_disk_fill": "disk_fill",
}


def execute_remediation(instance, alert, pending):
    metric = alert["metric"]
    severity = alert["severity"]

    action = ALLOWED_ACTIONS.get(metric, {}).get(severity)

    if action is None:
        print(f"REMEDIATION BLOCKED: Unsupported alert {metric}/{severity}")
        return False

    fault = FAULT_ACTIONS[action]

    # Only stop a known matching simulator fault.
    if instance.active_fault != fault:
        print(
            f"REMEDIATION SKIPPED: {instance.id} has no "
            f"matching active fault ({fault})"
        )
        return False

    instance.stop_fault()

    remediation_id = save_remediation(
        instance.id,
        metric,
        severity,
        action,
        "EXECUTED",
        "Simulator fault stopped; awaiting recovery verification",
    )

    pending[(instance.id, metric)] = {
        "id": remediation_id,
        "action": action,
        "checks": 0,
    }

    print(
        f"REMEDIATION EXECUTED: {instance.id} | "
        f"{metric} | {action}"
    )

    return True


def verify_remediation(reading, pending):
    instance_id = reading["instance_id"]

    thresholds = {
        "cpu": 70,
        "memory": 80,
        "disk": 75,
    }

    for metric in thresholds:
        key = (instance_id, metric)

        if key not in pending:
            continue

        value = reading.get(metric)

        if value is None:
            continue

        record = pending[key]
        record["checks"] += 1

        if value < thresholds[metric]:
            update_remediation_status(
                record["id"],
                "VERIFIED",
                f"{metric} recovered to {value}% after remediation",
            )

            print(
                f"REMEDIATION VERIFIED: {instance_id} | "
                f"{metric} = {value}%"
            )

            del pending[key]

        elif record["checks"] >= 12:
            update_remediation_status(
                record["id"],
                "UNVERIFIED",
                f"{metric} remains elevated after 12 readings",
            )

            print(
                f"REMEDIATION UNVERIFIED: {instance_id} | {metric}"
            )

            del pending[key]
