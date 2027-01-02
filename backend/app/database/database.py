from datetime import datetime, timezone

import sqlite3
from pathlib import Path


# ==========================================
# DATABASE CONFIGURATION
# ==========================================

DB_PATH = (
    Path(__file__).resolve().parents[2]
    / "data"
    / "cloudsentinel.db"
)


def get_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


# ==========================================
# INITIALIZE DATABASE
# ==========================================

def init_db():

    DB_PATH.parent.mkdir(parents=True, exist_ok=True)

    with get_connection() as conn:

        # Metrics table
        conn.execute("""
            CREATE TABLE IF NOT EXISTS metrics (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                instance_id TEXT NOT NULL,
                name TEXT NOT NULL,
                instance_type TEXT NOT NULL,
                cpu REAL,
                memory REAL,
                disk REAL,
                network_in REAL,
                network_out REAL
            )
        """)

        # Metrics index
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_metrics_instance_timestamp
            ON metrics(instance_id, timestamp)
        """)

        # Alert history
        conn.execute("""
            CREATE TABLE IF NOT EXISTS alerts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                instance_id TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                metric TEXT NOT NULL,
                severity TEXT NOT NULL,
                reason TEXT NOT NULL,
                score REAL
            )
        """)

        # Currently active alerts
        conn.execute("""
            CREATE TABLE IF NOT EXISTS active_alerts (
                instance_id TEXT NOT NULL,
                metric TEXT NOT NULL,
                severity TEXT NOT NULL,
                PRIMARY KEY (instance_id, metric)
            )
        """)

        # Fault injection history (Phase 6)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS faults (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                instance_id TEXT NOT NULL,
                fault_type TEXT NOT NULL,
                start_time TEXT NOT NULL,
                end_time TEXT
            )
        """)


# ==========================================
# SAVE METRIC READING
# ==========================================

def save_reading(reading):

    with get_connection() as conn:

        conn.execute("""
            INSERT INTO metrics (
                timestamp,
                instance_id,
                name,
                instance_type,
                cpu,
                memory,
                disk,
                network_in,
                network_out
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            reading["timestamp"],
            reading["instance_id"],
            reading["name"],
            reading["instance_type"],
            reading["cpu"],
            reading["memory"],
            reading["disk"],
            reading["network_in"],
            reading["network_out"]
        ))


# ==========================================
# GET RECENT HISTORICAL METRICS
# ==========================================

def get_recent_metric_values(instance_id, metric, limit=60):

    allowed_metrics = {"cpu", "memory", "disk"}

    if metric not in allowed_metrics:
        raise ValueError(f"Invalid metric: {metric}")

    with get_connection() as conn:

        rows = conn.execute(f"""
            SELECT {metric}
            FROM metrics
            WHERE instance_id = ?
            ORDER BY id DESC
            LIMIT ?
        """, (instance_id, limit)).fetchall()

    return [row[0] for row in reversed(rows)]


# ==========================================
# SAVE ALERT
# ==========================================

def save_alert(alert):

    with get_connection() as conn:

        cursor = conn.execute("""
            INSERT OR IGNORE INTO active_alerts (
                instance_id,
                metric,
                severity
            )
            VALUES (?, ?, ?)
        """, (
            alert["instance_id"],
            alert["metric"],
            alert["severity"]
        ))

        if cursor.rowcount == 0:
            return False

        conn.execute("""
            INSERT INTO alerts (
                instance_id,
                timestamp,
                metric,
                severity,
                reason,
                score
            )
            VALUES (?, ?, ?, ?, ?, ?)
        """, (
            alert["instance_id"],
            alert["timestamp"],
            alert["metric"],
            alert["severity"],
            alert["reason"],
            alert.get("score")
        ))

        return True


# ==========================================
# RESOLVE ALERT
# ==========================================

def resolve_alert(instance_id, metric):

    with get_connection() as conn:

        cursor = conn.execute("""
            DELETE FROM active_alerts
            WHERE instance_id = ?
            AND metric = ?
        """, (instance_id, metric))

        return cursor.rowcount > 0


# ==========================================
# GET ACTIVE ALERTS
# ==========================================

def get_active_alerts():

    with get_connection() as conn:

        rows = conn.execute("""
            SELECT instance_id, metric, severity
            FROM active_alerts
            ORDER BY instance_id, metric
        """).fetchall()

    return [dict(row) for row in rows]


# ==========================================
# SAVE INJECTED FAULT
# ==========================================

def save_fault(instance_id, fault_type, start_time):

    with get_connection() as conn:

        cursor = conn.execute("""
            INSERT INTO faults (
                instance_id,
                fault_type,
                start_time
            )
            VALUES (?, ?, ?)
        """, (
            instance_id,
            fault_type,
            start_time
        ))

        return cursor.lastrowid


# ==========================================
# END INJECTED FAULT
# ==========================================

def end_fault(fault_id, end_time):

    with get_connection() as conn:

        conn.execute("""
            UPDATE faults
            SET end_time = ?
            WHERE id = ?
        """, (
            end_time,
            fault_id
        ))
def save_detector_event(instance_id, timestamp, metric, detector, severity, reason, score=None):
    with get_connection() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS detector_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                instance_id TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                metric TEXT NOT NULL,
                detector TEXT NOT NULL,
                severity TEXT NOT NULL,
                reason TEXT NOT NULL,
                score REAL
            )
        """)

        conn.execute("""
            INSERT INTO detector_events (
                instance_id, timestamp, metric,
                detector, severity, reason, score
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            instance_id, timestamp, metric,
            detector, severity, reason, score
        ))

def get_recent_readings(instance_id, limit=60):
    with get_connection() as conn:
        rows = conn.execute("""
            SELECT timestamp, cpu, memory, disk, network_in, network_out
            FROM metrics
            WHERE instance_id = ?
            ORDER BY id DESC
            LIMIT ?
        """, (instance_id, limit)).fetchall()

    return [
        {
            "timestamp": row[0],
            "cpu": row[1],
            "memory": row[2],
            "disk": row[3],
            "network_in": row[4],
            "network_out": row[5]
        }
        for row in reversed(rows)
    ]


# ==========================================
# PHASE 9: REMEDIATION AUDIT
# ==========================================

def save_remediation(
    instance_id,
    metric,
    severity,
    action,
    status,
    message,
):
    with get_connection() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS remediations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                instance_id TEXT NOT NULL,
                metric TEXT NOT NULL,
                severity TEXT NOT NULL,
                action TEXT NOT NULL,
                status TEXT NOT NULL,
                message TEXT NOT NULL,
                timestamp TEXT NOT NULL
            )
        """)

        cursor = conn.execute("""
            INSERT INTO remediations (
                instance_id,
                metric,
                severity,
                action,
                status,
                message,
                timestamp
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            instance_id,
            metric,
            severity,
            action,
            status,
            message,
            datetime.now(timezone.utc).isoformat(),
        ))

        return cursor.lastrowid


def update_remediation_status(remediation_id, status, message):
    with get_connection() as conn:
        conn.execute("""
            UPDATE remediations
            SET status = ?, message = ?
            WHERE id = ?
        """, (status, message, remediation_id))
def get_remediation_history(limit=100):
    with get_connection() as conn:
        rows = conn.execute("""
            SELECT id, instance_id, metric, severity,
                   action, status, message, timestamp
            FROM remediations
            ORDER BY id DESC
            LIMIT ?
        """, (limit,)).fetchall()

    return [dict(row) for row in rows]