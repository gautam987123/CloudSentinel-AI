from datetime import datetime, timedelta, timezone
import threading
from contextlib import asynccontextmanager
from backend.app.container.monitor import start_monitor
from fastapi import FastAPI, HTTPException, Query

from backend.app.database.database import (
    get_connection,
    get_recent_readings,
    get_remediation_history,
)
from backend.app.cost.calculator import calculate_instance_cost
from backend.app.diagnosis.llm_diagnosis import diagnose_alert
from backend.app.ai.diagnosis import generate_diagnosis
from backend.app.forecasting import forecast_resource_usage
from backend.app.container.engine import (
    get_container_status,
    check_container_health,
    check_container_exists,
)
@asynccontextmanager
async def lifespan(app: FastAPI):

    stop_event = threading.Event()

    monitor_thread = threading.Thread(
        target=start_monitor,
        args=(stop_event,),
        daemon=True,
        name="cloudsentinel-container-monitor",
    )

    print("[STARTUP] Starting CloudSentinel container monitor...")
    monitor_thread.start()

    yield

    print("[SHUTDOWN] Stopping CloudSentinel container monitor...")
    stop_event.set()
    monitor_thread.join(timeout=15)

    if monitor_thread.is_alive():
        print("[WARNING] Monitor thread did not stop within 15 seconds.")
    else:
        print("[SHUTDOWN] Container monitor stopped successfully.")


app = FastAPI(
    title="CloudSentinel API",
    description="Infrastructure Monitoring Backend",
    version="1.1.0",
    lifespan=lifespan,
)

# ==========================================
# HELPER: CHECK INSTANCE
# ==========================================

def instance_exists(instance_id):

    with get_connection() as conn:

        row = conn.execute("""
            SELECT 1
            FROM metrics
            WHERE instance_id = ?
            LIMIT 1
        """, (instance_id,)).fetchone()

    return row is not None


# ==========================================
# HEALTH CHECK
# ==========================================

@app.get("/health")
def health_check():

    return {
        "status": "healthy",
        "message": "CloudSentinel API is running"
    }


# ==========================================
# LIST ALL INSTANCES
# ==========================================

@app.get("/instances")
def list_instances():

    with get_connection() as conn:

        rows = conn.execute("""
            SELECT m.instance_id, m.name, m.instance_type
            FROM metrics m
            JOIN (
                SELECT instance_id, MAX(id) AS latest_id
                FROM metrics
                GROUP BY instance_id
            ) latest
            ON m.id = latest.latest_id
            ORDER BY m.instance_id
        """).fetchall()

    return [dict(row) for row in rows]


# ==========================================
# GET HISTORICAL METRICS
# ==========================================

@app.get("/instances/{instance_id}/metrics")
def get_instance_metrics(
    instance_id: str,
    hours: int = Query(default=1, gt=0)
):

    if not instance_exists(instance_id):
        raise HTTPException(
            status_code=404,
            detail="Instance not found"
        )

    cutoff = (
        datetime.now(timezone.utc)
        - timedelta(hours=hours)
    ).isoformat()

    with get_connection() as conn:

        rows = conn.execute("""
            SELECT timestamp, cpu, memory, disk,
                   network_in, network_out
            FROM metrics
            WHERE instance_id = ?
            AND timestamp >= ?
            ORDER BY id ASC
        """, (instance_id, cutoff)).fetchall()

    return [dict(row) for row in rows]


# ==========================================
# GET LATEST METRICS
# ==========================================

@app.get("/instances/{instance_id}/latest")
def latest_metrics(instance_id: str):

    if not instance_exists(instance_id):
        raise HTTPException(
            status_code=404,
            detail="Instance not found"
        )

    with get_connection() as conn:

        row = conn.execute("""
            SELECT timestamp, instance_id, name,
                   instance_type, cpu, memory, disk,
                   network_in, network_out
            FROM metrics
            WHERE instance_id = ?
            ORDER BY id DESC
            LIMIT 1
        """, (instance_id,)).fetchone()

    return dict(row)

@app.get("/instances/{instance_id}/forecast")
def get_instance_forecast(instance_id: str):
    if not instance_exists(instance_id):
        raise HTTPException(status_code=404, detail="Instance not found")

    readings = get_recent_readings(instance_id, limit=60)

    return {
        "instance_id": instance_id,
        "memory": forecast_resource_usage(readings, "memory"),
        "disk": forecast_resource_usage(readings, "disk")
    }
# ==========================================
# GET ALERT HISTORY
# ==========================================

@app.get("/alerts")
def list_alerts(
    limit: int = Query(default=100, gt=0, le=1000)
):

    with get_connection() as conn:

        rows = conn.execute("""
            SELECT id, instance_id, timestamp,
                   metric, severity, reason, score
            FROM alerts
            ORDER BY id DESC
            LIMIT ?
        """, (limit,)).fetchall()

    return [dict(row) for row in rows]


# ==========================================
# PHASE 7: COST IMPACT & RECOMMENDATIONS
# ==========================================

@app.get("/instances/{instance_id}/cost")
def get_instance_cost(
    instance_id: str,
    estimated_hours_at_risk: float = Query(
        default=0,
        ge=0
    )
):

    if not instance_exists(instance_id):
        raise HTTPException(
            status_code=404,
            detail="Instance not found"
        )

    result = calculate_instance_cost(
        instance_id,
        estimated_hours_at_risk
    )

    if result is None:
        raise HTTPException(
            status_code=404,
            detail="No metric data available for this instance"
        )

    return result


# ==========================================
# AI INSTANCE DIAGNOSIS - PHASE 8
# ==========================================

@app.post("/instances/{instance_id}/diagnose")
def diagnose_instance(instance_id: str):

    if not instance_exists(instance_id):
        raise HTTPException(
            status_code=404,
            detail="Instance not found"
        )

    try:
        return generate_diagnosis(instance_id)

    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    except RuntimeError as exc:
        message = str(exc)
        status_code = (
            429 if "limit reached" in message.lower() else 503
        )
        raise HTTPException(
            status_code=status_code,
            detail=message
        )


# ==========================================
# PHASE 8: LLM ALERT DIAGNOSIS
# ==========================================

@app.get("/alerts/{alert_id}/diagnosis")
def get_alert_diagnosis(alert_id: int):

    with get_connection() as conn:

        alert = conn.execute("""
            SELECT id, instance_id, metric, severity, reason, score
            FROM alerts
            WHERE id = ?
        """, (alert_id,)).fetchone()

    if alert is None:
        raise HTTPException(
            status_code=404,
            detail="Alert not found"
        )

    alert = dict(alert)

    metric = alert["metric"].lower()

    allowed_metrics = {
        "cpu": "cpu",
        "memory": "memory",
        "disk": "disk"
    }

    value = None

    if metric in allowed_metrics:

        column = allowed_metrics[metric]

        with get_connection() as conn:

            reading = conn.execute(
                f"""
                SELECT {column}
                FROM metrics
                WHERE instance_id = ?
                ORDER BY id DESC
                LIMIT 1
                """,
                (alert["instance_id"],)
            ).fetchone()

        if reading:
            value = reading[column]

    return diagnose_alert(
        instance_id=alert["instance_id"],
        metric=alert["metric"],
        value=value,
        severity=alert["severity"],
        reason=alert["reason"]
    )
# ==========================================
# PHASE 10: CONTAINER SELF-HEALING
# ==========================================

@app.get("/container/status")
def container_status():

    exists = check_container_exists()

    if not exists:
        return {
            "container": "cs-server-01",
            "exists": False,
            "container_status": "NOT_FOUND",
            "http_status": "UNKNOWN",
        }

    status = get_container_status()
    healthy = check_container_health()

    return {
        "container": "cs-server-01",
        "exists": True,
        "container_status": status,
        "http_status": "HEALTHY" if healthy else "DOWN",
    }


@app.get("/container/remediations")
def container_remediations(
    limit: int = Query(default=100, gt=0, le=1000)
):

    return get_remediation_history(limit)
