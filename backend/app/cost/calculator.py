
from datetime import datetime, timedelta, timezone

from backend.app.database.database import get_connection

from backend.app.cost.pricing import (
    REGION,
    REGION_NAME,
    CURRENCY,
    PRICING_MODEL,
    PRICING_DATE,
    HOURS_PER_MONTH,
    INSTANCE_PRICES,
    SMALLER_INSTANCE,
    LARGER_INSTANCE,
    get_hourly_price,
    get_monthly_price
)


# ==========================================
# COST CALCULATOR CONFIGURATION
# ==========================================

LOW_CPU_THRESHOLD = 20
LOW_MEMORY_THRESHOLD = 20

HIGH_CPU_THRESHOLD = 85
HIGH_MEMORY_THRESHOLD = 85

MONITORING_WINDOW_HOURS = 24

DOWNTIME_COST_PER_HOUR = 100


# ==========================================
# HELPER: CALCULATE AVERAGE
# ==========================================

def calculate_average(values):

    valid_values = [
        value for value in values
        if value is not None
    ]

    if not valid_values:
        return None

    return sum(valid_values) / len(valid_values)


# ==========================================
# GET INSTANCE METRICS
# ==========================================

def get_instance_metrics(instance_id):

    with get_connection() as conn:

        rows = conn.execute("""
            SELECT timestamp, instance_type, cpu, memory
            FROM metrics
            WHERE instance_id = ?
            ORDER BY id DESC
            LIMIT 10000
        """, (instance_id,)).fetchall()

    if not rows:
        return None

    instance_type = rows[0]["instance_type"]

    now = datetime.now(timezone.utc)

    cutoff = now - timedelta(
        hours=MONITORING_WINDOW_HOURS
    )

    recent_rows = []

    for row in rows:

        try:
            timestamp = datetime.fromisoformat(
                row["timestamp"]
            )

            if timestamp.tzinfo is None:
                timestamp = timestamp.replace(
                    tzinfo=timezone.utc
                )

            if cutoff <= timestamp <= now:
                recent_rows.append(row)

        except (ValueError, TypeError):
            continue

    cpu_values = [
        row["cpu"] for row in recent_rows
        if row["cpu"] is not None
    ]

    memory_values = [
        row["memory"] for row in recent_rows
        if row["memory"] is not None
    ]

    average_cpu = calculate_average(cpu_values)
    average_memory = calculate_average(memory_values)

    # Check whether the readings cover the complete window.

    sufficient_history = False

    if recent_rows and average_cpu is not None and average_memory is not None:

        oldest_timestamp = datetime.fromisoformat(
            recent_rows[-1]["timestamp"]
        )

        if oldest_timestamp.tzinfo is None:
            oldest_timestamp = oldest_timestamp.replace(
                tzinfo=timezone.utc
            )

        coverage = now - oldest_timestamp

        sufficient_history = (
            coverage >= timedelta(
                hours=MONITORING_WINDOW_HOURS
            )
        )

    return {
        "instance_type": instance_type,
        "average_cpu": average_cpu,
        "average_memory": average_memory,
        "readings_count": len(recent_rows),
        "sufficient_history": sufficient_history
    }


# ==========================================
# MAIN COST CALCULATOR
# ==========================================

def calculate_instance_cost(
    instance_id,
    estimated_hours_at_risk=0
):

    metrics = get_instance_metrics(instance_id)

    if metrics is None:
        return None

    instance_type = metrics["instance_type"]

    hourly_price = get_hourly_price(instance_type)

    monthly_cost = get_monthly_price(instance_type)

    if hourly_price is None:

        return {
            "instance_id": instance_id,
            "instance_type": instance_type,
            "status": "unknown_pricing",
            "recommendation": (
                "No pricing information available "
                "for this instance type."
            )
        }

    average_cpu = metrics["average_cpu"]
    average_memory = metrics["average_memory"]

    potential_saving = 0
    additional_cost = 0

    estimated_downtime_cost = (
        DOWNTIME_COST_PER_HOUR * estimated_hours_at_risk
    )

    recommendation = ""
    status = ""

    # ======================================
    # CHECK HISTORICAL DATA
    # ======================================

    if not metrics["sufficient_history"]:

        status = "insufficient_history"

        recommendation = (
            "Collect at least 24 hours of monitoring "
            "data before making rightsizing recommendations."
        )

    # ======================================
    # UNDERUTILIZED INSTANCE
    # ======================================

    elif (
        average_cpu < LOW_CPU_THRESHOLD
        and average_memory < LOW_MEMORY_THRESHOLD
    ):

        smaller_type = SMALLER_INSTANCE.get(
            instance_type
        )

        if (
            smaller_type is not None
            and get_hourly_price(smaller_type) is not None
            and get_hourly_price(smaller_type) < hourly_price
        ):

            smaller_monthly_cost = get_monthly_price(
                smaller_type
            )

            potential_saving = (
                monthly_cost - smaller_monthly_cost
            )

            status = "underutilized"

            recommendation = (
                f"Consider downsizing from {instance_type} "
                f"to {smaller_type}."
            )

        else:

            status = "underutilized"

            recommendation = (
                "Instance utilization is low, but no "
                "smaller priced instance is configured."
            )

    # ======================================
    # OVERLOADED INSTANCE
    # ======================================

    elif (
        average_cpu >= HIGH_CPU_THRESHOLD
        or average_memory >= HIGH_MEMORY_THRESHOLD
    ):

        larger_type = LARGER_INSTANCE.get(
            instance_type
        )

        if (
            larger_type is not None
            and get_hourly_price(larger_type) is not None
            and get_hourly_price(larger_type) > hourly_price
        ):

            larger_monthly_cost = get_monthly_price(
                larger_type
            )

            additional_cost = (
                larger_monthly_cost - monthly_cost
            )

            status = "overloaded"

            recommendation = (
                f"Consider scaling up from {instance_type} "
                f"to {larger_type}, or investigate workload demand."
            )

        else:

            status = "overloaded"

            recommendation = (
                "High resource utilization detected. "
                "Investigate workload demand and capacity."
            )

    # ======================================
    # NORMAL UTILIZATION
    # ======================================

    else:

        status = "normal"

        recommendation = (
            "Resource utilization is within the configured "
            "thresholds. No rightsizing recommendation."
        )

    # ======================================
    # FINAL RESULT
    # ======================================

    return {
        "instance_id": instance_id,
        "instance_type": instance_type,

        "utilization": {
            "average_cpu": (
                round(average_cpu, 2)
                if average_cpu is not None else None
            ),
            "average_memory": (
                round(average_memory, 2)
                if average_memory is not None else None
            )
        },

        "readings_count": metrics["readings_count"],

        "status": status,

        "current_monthly_cost": round(
            monthly_cost, 2
        ),

        "potential_monthly_saving": round(
            potential_saving, 2
        ),

        "estimated_additional_monthly_cost": round(
            additional_cost, 2
        ),

        "estimated_downtime_cost": round(
            estimated_downtime_cost, 2
        ),

        "recommendation": recommendation,

        "assumptions": {
            "region": REGION,
            "region_name": REGION_NAME,
            "currency": CURRENCY,
            "pricing_model": PRICING_MODEL,
            "pricing_date": PRICING_DATE,
            "hours_per_month": HOURS_PER_MONTH,
            "monitoring_window_hours": MONITORING_WINDOW_HOURS,
            "downtime_cost_per_hour": DOWNTIME_COST_PER_HOUR,
            "estimated_hours_at_risk": estimated_hours_at_risk,
            "pricing_is_illustrative": True
        }
    }

