import numpy as np

from backend.app import config


def detect_statistical(
    instance_id,
    timestamp,
    metric,
    historical_values,
    current_value
):
    window_size = config.ROLLING_WINDOW_SIZE
    if current_value is None:
        return None

    # Make sure we have enough historical readings
    if len(historical_values) < window_size:
        return None

    # Take the most recent historical readings
    history = np.array(historical_values[-window_size:])

    # Calculate mean and standard deviation
    mean = np.mean(history)
    std = np.std(history)

    # Handle a perfectly stable historical baseline
    if std == 0:
        if current_value == mean:
            return None

        z_score = None

    else:
        z_score = (current_value - mean) / std

        if z_score <= config.Z_SCORE_THRESHOLD:
            return None

    return {
        "instance_id": instance_id,
        "timestamp": timestamp,
        "metric": metric,
        "severity": "WARNING",
        "reason": f"Unusual {metric} increase detected",
        "score": float(z_score) if z_score is not None else None
    }