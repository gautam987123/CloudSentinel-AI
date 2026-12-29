
from backend.app import config


def check_persistence(anomaly_history):

    required = config.CONSECUTIVE_READINGS_REQUIRED

    if len(anomaly_history) < required:
        return False

    recent = anomaly_history[-required:]

    return all(recent)
