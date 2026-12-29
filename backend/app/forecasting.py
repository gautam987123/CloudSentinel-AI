
from datetime import datetime

import numpy as np
from sklearn.linear_model import LinearRegression


def forecast_resource_usage(historical_readings, metric):

    # Only memory and disk forecasting are supported
    if metric not in ("memory", "disk"):
        raise ValueError("Metric must be memory or disk")

    # Need at least 3 readings to calculate a trend
    if len(historical_readings) < 3:
        return {
            "metric": metric,
            "forecast": "insufficient data"
        }

    # Extract timestamps and metric values
    timestamps = [
        datetime.fromisoformat(reading["timestamp"])
        for reading in historical_readings
    ]

    values = np.array([
        reading[metric]
        for reading in historical_readings
    ], dtype=float)

    # Convert timestamps into elapsed hours
    start_time = timestamps[0]

    elapsed_hours = np.array([
        (timestamp - start_time).total_seconds() / 3600
        for timestamp in timestamps
    ]).reshape(-1, 1)

    # Train Linear Regression
    model = LinearRegression()
    model.fit(elapsed_hours, values)

    # Calculate growth rate
    slope = float(model.coef_[0])
    current_value = float(values[-1])

    # Resource-specific thresholds
    thresholds = {
        "memory": {"warning": 80, "critical": 90},
        "disk": {"warning": 75, "critical": 90}
    }

    warning_threshold = thresholds[metric]["warning"]
    critical_threshold = thresholds[metric]["critical"]

    # Calculate estimated time to reach 100%
    # Only possible when usage is increasing and below capacity.
    hours_to_full = None

    if slope > 0 and current_value < 100:
        hours_to_full = float((100 - current_value) / slope)

    # Capacity already reached
    if current_value >= 100:
        return {
            "metric": metric,
            "current_usage": current_value,
            "forecast": "capacity reached",
            "growth_rate_per_hour": slope,
            "hours_to_full": 0.0
        }

    # Critical utilization
    if current_value >= critical_threshold:
        return {
            "metric": metric,
            "current_usage": current_value,
            "forecast": "critical utilization",
            "growth_rate_per_hour": slope,
            "hours_to_full": hours_to_full,
            "warning": "Resource usage is already at a critical level."
        }

    # Warning utilization
    if current_value >= warning_threshold:
        return {
            "metric": metric,
            "current_usage": current_value,
            "forecast": "warning utilization",
            "growth_rate_per_hour": slope,
            "hours_to_full": hours_to_full,
            "warning": "Resource usage is already elevated."
        }

    # No increasing trend
    if slope <= 0:
        return {
            "metric": metric,
            "current_usage": current_value,
            "forecast": "no risk detected",
            "growth_rate_per_hour": slope,
            "hours_to_full": None
        }

    # Increasing trend below warning threshold
    return {
        "metric": metric,
        "current_usage": current_value,
        "growth_rate_per_hour": slope,
        "hours_to_full": hours_to_full,
        "forecast": f"Approximately {hours_to_full:.2f} hours until 100%",
        "warning": "Estimate assumes the current linear trend continues."
    }
