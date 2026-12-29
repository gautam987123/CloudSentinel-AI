import json
from statistics import mean

from backend.app.database.database import (
    get_connection,
    get_recent_readings,
    get_active_alerts,
)
from backend.app.forecasting import forecast_resource_usage
from backend.app.cost.calculator import calculate_instance_cost


def build_diagnosis_evidence(instance_id):
    readings = get_recent_readings(instance_id, limit=60)

    if not readings:
        return None

    latest = readings[-1]

    def average(metric):
        values = [
            reading[metric]
            for reading in readings
            if reading.get(metric) is not None
        ]
        return round(mean(values), 2) if values else None

    active_alerts = [
        alert for alert in get_active_alerts()
        if alert["instance_id"] == instance_id
    ]

    with get_connection() as conn:
        alert_rows = conn.execute(
            """
            SELECT metric, severity, reason, score, timestamp
            FROM alerts
            WHERE instance_id = ?
            ORDER BY id DESC
            LIMIT 1
            """,
            (instance_id,),
        ).fetchall()

        fault_row = conn.execute(
            """
            SELECT fault_type, start_time
            FROM faults
            WHERE instance_id = ?
              AND end_time IS NULL
            ORDER BY id DESC
            LIMIT 1
            """,
            (instance_id,),
        ).fetchone()

        instance_row = conn.execute(
            """
            SELECT instance_type
            FROM metrics
            WHERE instance_id = ?
            ORDER BY id DESC
            LIMIT 1
            """,
            (instance_id,),
        ).fetchone()

    forecasts = {
        metric: forecast_resource_usage(readings, metric)
        for metric in ("memory", "disk")
    }

    cost_result = calculate_instance_cost(instance_id)

    cost = None
    if cost_result:
        cost = {
            "status": cost_result.get("status"),
            "current_monthly_cost": cost_result.get(
                "current_monthly_cost"
            ),
            "potential_monthly_saving": cost_result.get(
                "potential_monthly_saving"
            ),
            "recommendation": cost_result.get("recommendation"),
        }

        # Do not present missing averages as measured values.
        utilization = cost_result.get("utilization")
        if utilization:
            cost["utilization"] = utilization

    evidence = {
        "instance_id": instance_id,
        "instance_type": (
            instance_row["instance_type"] if instance_row else None
        ),
        "readings_count": len(readings),
        "latest": {
            "timestamp": latest["timestamp"],
            "cpu": latest.get("cpu", 0),
            "memory": latest.get("memory", 0),
            "disk": latest.get("disk", 0),
        },
        "recent_averages": {
            metric: average(metric)
            for metric in ("cpu", "memory", "disk")
        },
        "active_alerts": active_alerts,
        "latest_historical_alert": (
            dict(alert_rows[0]) if alert_rows else None
        ),
        "forecasts": forecasts,
        "cost": cost,
        "known_active_fault": (
            dict(fault_row) if fault_row else None
        ),
    }

    return evidence


def compact_evidence(evidence):
    """Return compact JSON for the LLM request."""
    return json.dumps(
        evidence,
        separators=(",", ":"),
        default=str,
    )


def generate_diagnosis(instance_id):
    import hashlib
    import os
    from datetime import datetime, timedelta, timezone
    from pathlib import Path

    from dotenv import load_dotenv
    from google import genai

    model_name = "gemini-3.5-flash-lite"
    max_calls_per_hour = 20

    # Load the project-root .env file, regardless of the working directory.
    project_root = Path(__file__).resolve().parents[3]
    load_dotenv(dotenv_path=project_root / ".env")

    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not configured.")

    evidence = build_diagnosis_evidence(instance_id)
    if evidence is None:
        raise ValueError("No metric data found for this instance.")

    evidence_json = compact_evidence(evidence)
    evidence_hash = hashlib.sha256(
    (evidence_json + "|urgency-policy-v1").encode("utf-8")
    ).hexdigest()

    now = datetime.now(timezone.utc)
    created_at = now.isoformat()
    cutoff = (now - timedelta(hours=1)).isoformat()

    # Create the audit/cache table and check for an identical diagnosis.
    with get_connection() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS diagnoses (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                instance_id TEXT NOT NULL,
                evidence_hash TEXT NOT NULL,
                evidence_json TEXT NOT NULL,
                diagnosis_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(instance_id, evidence_hash)
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS diagnosis_api_calls (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL
            )
        """)

        cached = conn.execute("""
            SELECT diagnosis_json, evidence_json, created_at
            FROM diagnoses
            WHERE instance_id = ? AND evidence_hash = ?
        """, (instance_id, evidence_hash)).fetchone()

        if cached:
            return {
                "instance_id": instance_id,
                "diagnosis": json.loads(cached["diagnosis_json"]),
                "evidence": json.loads(cached["evidence_json"]),
                "cached": True,
                "created_at": cached["created_at"],
            }

        calls = conn.execute("""
            SELECT COUNT(*)
            FROM diagnosis_api_calls
            WHERE created_at >= ?
        """, (cutoff,)).fetchone()[0]

    if calls >= max_calls_per_hour:
        raise RuntimeError(
            "Diagnosis API limit reached. Try again later."
        )

    prompt = f"""
You are a careful cloud operations assistant for CloudSentinel-AI.

Analyze ONLY the supplied JSON evidence.

Strict rules:
- Never invent metrics, events, causes, or infrastructure details.
- Do not treat historical alerts as currently active alerts.
- A null value means the information is unavailable.
- If evidence is insufficient, explicitly say "not enough data".
- Treat forecasts as estimates, not guarantees.
- Do not claim a known fault unless known_active_fault contains one.
- Do not claim a cost risk from illustrative pricing alone.
- Recommend practical actions supported by the evidence.

Return ONLY valid JSON using exactly this structure:
{{
  "summary": "Short explanation",
  "likely_causes": ["Evidence-supported cause or not enough data"],
  "recommended_actions": ["Practical action"],
  "urgency": "LOW"
}}

Urgency must be one of: LOW, MEDIUM, HIGH, CRITICAL.

Evidence:
{evidence_json}
"""

    try:
        # Record the attempt before contacting Gemini, including failures.
        with get_connection() as conn:
            conn.execute(
                "INSERT INTO diagnosis_api_calls (created_at) VALUES (?)",
                (created_at,),
            )

        client = genai.Client(api_key=api_key)
        response = client.models.generate_content(
            model=model_name,
            contents=prompt,
        )

        response_text = response.text
        if not response_text:
            raise ValueError("Gemini returned an empty response.")

        diagnosis = json.loads(response_text)

        required_keys = {
            "summary",
            "likely_causes",
            "recommended_actions",
            "urgency",
        }

        if not isinstance(diagnosis, dict) or not required_keys.issubset(
            diagnosis
        ):
            raise ValueError("Gemini returned an invalid diagnosis structure.")

        if diagnosis["urgency"] not in {
            "LOW", "MEDIUM", "HIGH", "CRITICAL"
        }:
            raise ValueError("Gemini returned an invalid urgency value.")

        if not isinstance(diagnosis["likely_causes"], list):
            raise ValueError("likely_causes must be a list.")

        if not isinstance(diagnosis["recommended_actions"], list):
            raise ValueError("recommended_actions must be a list.")

        # Enforce urgency using actual infrastructure evidence.
        latest = evidence["latest"]

        urgency_rank = {
            "LOW": 0,
            "MEDIUM": 1,
            "HIGH": 2,
            "CRITICAL": 3
        }

        required_urgency = "LOW"

        # Current resource utilization thresholds.
        if (
            latest.get("memory", 0) >= 100
            or latest.get("disk", 0) >= 100
        ):
            required_urgency = "CRITICAL"

        elif (
            latest.get("cpu", 0) >= 85
            or latest.get("memory", 0) >= 90
            or latest.get("disk", 0) >= 90
        ):
            required_urgency = "HIGH"

        elif (
            latest.get("cpu", 0) >= 70
            or latest.get("memory", 0) >= 80
            or latest.get("disk", 0) >= 75
        ):
            required_urgency = "MEDIUM"

        # Forecast evidence can also increase urgency.
        for forecast in evidence.get("forecasts", {}).values():
            status = forecast.get("forecast", "")

            if status == "capacity reached":
                required_urgency = "CRITICAL"
            elif status == "critical utilization":
                if urgency_rank[required_urgency] < 2:
                    required_urgency = "HIGH"
            elif status == "warning utilization":
                if urgency_rank[required_urgency] < 1:
                    required_urgency = "MEDIUM"

        # Never allow Gemini to assign lower urgency than required.
        if urgency_rank[diagnosis["urgency"]] < urgency_rank[required_urgency]:
            diagnosis["urgency"] = required_urgency

    except Exception as exc:
        raise RuntimeError(f"Diagnosis generation failed: {exc}") from exc

    diagnosis_json = json.dumps(diagnosis, separators=(",", ":"))

    # Store both the diagnosis and the exact evidence used to produce it.
    with get_connection() as conn:
        conn.execute("""
            INSERT OR IGNORE INTO diagnoses (
                instance_id,
                evidence_hash,
                evidence_json,
                diagnosis_json,
                created_at
            )
            VALUES (?, ?, ?, ?, ?)
        """, (
            instance_id,
            evidence_hash,
            evidence_json,
            diagnosis_json,
            created_at,
        ))

        # Read the stored row so concurrent requests return the same result.
        stored = conn.execute("""
            SELECT diagnosis_json, evidence_json, created_at
            FROM diagnoses
            WHERE instance_id = ? AND evidence_hash = ?
        """, (instance_id, evidence_hash)).fetchone()

    return {
        "instance_id": instance_id,
        "diagnosis": json.loads(stored["diagnosis_json"]),
        "evidence": json.loads(stored["evidence_json"]),
        "cached": False,
        "created_at": stored["created_at"],
    }
