import numpy as np

from sklearn.ensemble import IsolationForest
from sklearn.preprocessing import StandardScaler

from backend.app import config


def detect_isolation_forest(
    instance_id,
    timestamp,
    historical_readings,
    current_reading
):
    features = [
        "cpu",
        "memory",
        "disk",
        "network_in",
        "network_out"
    ]

    # Use only metrics available in the current reading
    available_features = [
        feature for feature in features
        if current_reading.get(feature) is not None
    ]

    # Need at least two features
    if len(available_features) < 2:
        return None

    # Keep only historical readings with complete values
    valid_history = [
        reading for reading in historical_readings
        if all(reading.get(feature) is not None
               for feature in available_features)
    ]

    if len(valid_history) < config.ROLLING_WINDOW_SIZE:
        return None

    history = np.array([
        [reading[feature] for feature in available_features]
        for reading in valid_history[-config.ROLLING_WINDOW_SIZE:]
    ])

    current = np.array([
        [current_reading[feature] for feature in available_features]
    ])

    scaler = StandardScaler()
    history_scaled = scaler.fit_transform(history)
    current_scaled = scaler.transform(current)

    model = IsolationForest(
        n_estimators=100,
        contamination="auto",
        random_state=42
    )

    model.fit(history_scaled)

    prediction = model.predict(current_scaled)

    if prediction[0] == 1:
        return None

    return {
        "instance_id": instance_id,
        "timestamp": timestamp,
        "severity": "WARNING",
        "reason": "Unusual combination of infrastructure metrics detected",
        "score": float(model.decision_function(current_scaled)[0])
    }