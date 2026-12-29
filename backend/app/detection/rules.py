
from backend.app import config


def detect_rule_based(instance_id, timestamp, metrics):

    alerts = []

    # Define thresholds for each metric
    metric_thresholds = {
        "cpu": (
            config.CPU_WARNING_THRESHOLD,
            config.CPU_CRITICAL_THRESHOLD
        ),
        "memory": (
            config.MEMORY_WARNING_THRESHOLD,
            config.MEMORY_CRITICAL_THRESHOLD
        ),
        "disk": (
            config.DISK_WARNING_THRESHOLD,
            config.DISK_CRITICAL_THRESHOLD
        )
    }

   
    for metric, (warning, critical) in metric_thresholds.items():

        value = metrics.get(metric)

        if value is None:
            continue

        if value >= critical:
            severity = "CRITICAL"
            reason = f"{metric} usage is critically high"

        elif value >= warning:
            severity = "WARNING"
            reason = f"{metric} usage is high"

        else:
            continue

        alerts.append({
            "instance_id": instance_id,
            "timestamp": timestamp,
            "metric": metric,
            "severity": severity,
            "reason": reason,
            "score": value
        })

    return alerts
    
