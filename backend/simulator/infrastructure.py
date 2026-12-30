
import random
import time
random.seed(42)
from datetime import datetime, timezone
from backend.app import config
from backend.app.database.database import (
    init_db,
    save_reading,
    save_alert,
    resolve_alert,
    get_recent_metric_values,
    get_recent_readings,
    save_detector_event,
    save_fault,
    end_fault
)

from backend.app.detection.rules import detect_rule_based
from backend.app.detection.statistical import detect_statistical
from backend.app.detection.persistence import check_persistence
from backend.app.detection.isolation_forest import detect_isolation_forest
from backend.app.sources.aws_cloudwatch import AWSCloudWatchSource
from backend.app.remediation.engine import (
    execute_remediation,
    verify_remediation,
)


MONITOR_INTERVAL_SECONDS = 5


# ==========================================
# EC2 INSTANCE
# ==========================================

class EC2Instance:

    def __init__(
        self,
        instance_id,
        name,
        instance_type,
        cpu,
        memory,
        disk,
        network_in,
        network_out
    ):

        self.id = instance_id
        self.name = name
        self.instance_type = instance_type

        self.cpu = cpu
        self.memory = memory
        self.disk = disk
        self.disk_baseline = disk

        self.network_in = network_in
        self.network_out = network_out
        self.active_fault = None
        self.fault_end_time = None
        self.fault_id = None

    def update_metrics(self):

        # CPU behaviour
        if self.active_fault == "cpu_runaway":
            self.cpu = min(100, self.cpu + 10)
        else:
            self.cpu = max(0, min(100, self.cpu + random.randint(-8, 8)))

        # Memory behaviour
        if self.active_fault == "memory_leak":
            self.memory = min(100, self.memory + 10)
        else:
            self.memory = max(0, min(100, self.memory + random.randint(-5, 5)))

        # Disk behaviour
        if self.active_fault == "disk_fill":
            self.disk = min(100, self.disk + 5)
        else:
            # Keep disk usage fluctuating around its normal baseline
            self.disk += (
                (self.disk_baseline - self.disk) * 0.15
                + random.uniform(-0.8, 0.8)
            )
            self.disk = max(0, min(100, self.disk))

        # Network behaviour
        if self.active_fault == "traffic_spike":
            self.network_in += random.randint(1000000, 3000000)
            self.network_out += random.randint(1000000, 3000000)
        else:
            self.network_in = max(0, self.network_in + random.randint(-100000, 200000))
            self.network_out = max(0, self.network_out + random.randint(-80000, 150000))
    def start_fault(self, fault_type):

        if self.active_fault is not None:
            raise RuntimeError("A fault is already active")

        self.active_fault = fault_type

        start_time = datetime.now(timezone.utc).isoformat()

        self.fault_id = save_fault(
            self.id,
            fault_type,
            start_time
        )

    def stop_fault(self):

        if self.fault_id is not None:

            end_time = datetime.now(timezone.utc).isoformat()

            end_fault(
                self.fault_id,
                end_time
            )

        self.active_fault = None
        self.fault_end_time = None
        self.fault_id = None
    def get_status(self):

        if (
            self.cpu >= 85
            or self.memory >= 90
            or self.disk >= 90
        ):
            return "CRITICAL"

        if (
            self.cpu >= 70
            or self.memory >= 80
            or self.disk >= 75
        ):
            return "WARNING"

        return "HEALTHY"

    def display_metrics(self):

        print("------------------------------")
        print(f"Instance ID: {self.id}")
        print(f"Name: {self.name}")
        print(f"Type: {self.instance_type}")
        print(f"CPU: {self.cpu} %")
        print(f"Memory: {self.memory} %")
        print(f"Disk: {self.disk} %")
        print(f"Network In: {self.network_in} bytes")
        print(f"Network Out: {self.network_out} bytes")
        print(f"Status: {self.get_status()}")


# ==========================================
# INFRASTRUCTURE SIMULATOR
# ==========================================

class InfrastructureSimulator:

    def __init__(self):

        self.instances = []
        self.anomaly_history = {}
        self.remediation_pending = {}

        # Automatic fault injection schedule
        self.next_fault_interval = 12
        self.fault_duration_intervals = 6

    def create_infrastructure(self):

        self.instances = [

            # Healthy instance
            EC2Instance(
                "i-sim-0001",
                "EC2-01",
                "t2.micro",
                35, 48, 35,
                400000, 150000
            ),

            # CPU overload
            EC2Instance(
                "i-sim-0002",
                "EC2-02",
                "t2.medium",
                92, 60, 40,
                900000, 600000
            ),

            # Memory pressure
            EC2Instance(
                "i-sim-0003",
                "EC2-03",
                "t2.small",
                15, 88, 45,
                100000, 50000
            ),

            # Critical disk usage
            EC2Instance(
                "i-sim-0004",
                "EC2-04",
                "t2.large",
                45, 55, 95,
                700000, 400000
            ),

            # Moderate resource usage
            EC2Instance(
                "i-sim-0005",
                "EC2-05",
                "t2.medium",
                65, 65, 60,
                500000, 250000
            )

        ]

    def manage_faults(self, interval):

        # Stop faults whose duration has expired
        for instance in self.instances:

            if (
                instance.active_fault is not None
                and instance.fault_end_time is not None
                and interval >= instance.fault_end_time
            ):
                print(f"Stopping {instance.active_fault} on {instance.id}")
                instance.stop_fault()

        # Start a new fault at the scheduled interval
        if interval >= self.next_fault_interval:

            candidates = [
                instance for instance in self.instances
                if instance.active_fault is None
            ]

            if candidates:

                instance = random.choice(candidates)

                fault_type = random.choice([
                    "memory_leak",
                    "cpu_runaway",
                    "disk_fill",
                    "traffic_spike"
                ])

                instance.start_fault(fault_type)

                instance.fault_end_time = (
                    interval + self.fault_duration_intervals
                )

                print(
                    f"INJECTING FAULT: {fault_type} "
                    f"on {instance.id}"
                )

            self.next_fault_interval += 12

    # ======================================
    # SAVE METRICS + DETECT ANOMALIES
    # ======================================

    def save_metrics(self, readings):

        for reading in readings:

            instance_id = reading["instance_id"]
            timestamp = reading["timestamp"]

            # STEP 1: Rule-based detection

            alerts = detect_rule_based(
                instance_id,
                timestamp,
                reading
            )

            for alert in alerts:
                save_detector_event(
                    instance_id=instance_id,
                    timestamp=timestamp,
                    metric=alert["metric"],
                    detector="rules",
                    severity=alert["severity"],
                    reason=alert["reason"],
                    score=alert.get("score")
                )

            active_metrics = {
                alert["metric"] for alert in alerts
            }

            # STEP 2: Statistical detection

            for metric in ("cpu", "memory", "disk"):

                current_value = reading.get(metric)

                # Skip metrics unavailable from AWS
                if current_value is None:
                    continue

                historical_values = get_recent_metric_values(
                    instance_id,
                    metric,
                    limit=config.ROLLING_WINDOW_SIZE
                )

                historical_values = [
                    value for value in historical_values
                    if value is not None
                ]

                statistical_alert = detect_statistical(
                    instance_id,
                    timestamp,
                    metric,
                    historical_values,
                    current_value
                )

                # STEP 3: Persistence filtering

                key = (instance_id, metric)

                if key not in self.anomaly_history:
                    self.anomaly_history[key] = []

                is_anomaly = statistical_alert is not None

                self.anomaly_history[key].append(is_anomaly)

                required = config.CONSECUTIVE_READINGS_REQUIRED

                self.anomaly_history[key] = (
                    self.anomaly_history[key][-required:]
                )

                if (
                    is_anomaly
                    and check_persistence(
                        self.anomaly_history[key]
                    )
                ):

                    alerts.append(statistical_alert)
                    active_metrics.add(metric)

                    save_detector_event(
                        instance_id=instance_id,
                        timestamp=timestamp,
                        metric=metric,
                        detector="statistical",
                        severity=statistical_alert["severity"],
                        reason=statistical_alert["reason"],
                        score=statistical_alert.get("score")
                    )

            # STEP 3.5: Isolation Forest detection

            historical_readings = get_recent_readings(
                instance_id,
                limit=config.ROLLING_WINDOW_SIZE
            )

            isolation_alert = detect_isolation_forest(
                instance_id,
                timestamp,
                historical_readings,
                reading
            )

            if isolation_alert is not None:
                save_detector_event(
                    instance_id=instance_id,
                    timestamp=timestamp,
                    metric="combined",
                    detector="isolation_forest",
                    severity=isolation_alert["severity"],
                    reason=isolation_alert["reason"],
                    score=isolation_alert.get("score")
                )

            # STEP 4: Save current reading

            save_reading(reading)

            # STEP 5: Save detected alerts

            for alert in alerts:

                inserted = save_alert(alert)

                if inserted:
                    print(
                        f"ALERT: {alert['instance_id']} | "
                        f"{alert['metric']} | "
                        f"{alert['severity']} | "
                        f"{alert['reason']}"
                    )

                    # Phase 9: simulator-only automatic remediation
                    if self.instances:
                        instance = next(
                            (
                                item for item in self.instances
                                if item.id == alert["instance_id"]
                            ),
                            None,
                        )

                        if instance is not None:
                            execute_remediation(
                                instance,
                                alert,
                                self.remediation_pending,
                            )

            # STEP 6: Resolve recovered metrics

            for metric in ("cpu", "memory", "disk"):

                # Do not resolve alerts when data is unavailable
                if (
                    reading.get(metric) is not None
                    and metric not in active_metrics
                ):

                    resolve_alert(
                        instance_id,
                        metric
                    )

    # ======================================
    # MAIN SIMULATION LOOP
    # ======================================

    def run(self):

        init_db()

        source_name = config.METRIC_SOURCE.upper()

        if source_name == "SIMULATOR":
            self.create_infrastructure()
            interval_seconds = MONITOR_INTERVAL_SECONDS
            aws_source = None

        elif source_name == "AWS":
            aws_source = AWSCloudWatchSource(
                region=config.AWS_REGION
            )
            interval_seconds = 300

        else:
            raise ValueError(
                f"Unsupported metric source: {source_name}"
            )

        print(
            f"\\nCloudSentinel-AI Monitoring Started | Source: {source_name}"
        )

        interval = 1

        try:

            while True:

                print(
                    f"\\n========== MONITORING INTERVAL {interval} =========="
                )

                if source_name == "SIMULATOR":

                    timestamp = datetime.now(
                        timezone.utc
                    ).isoformat()

                    self.manage_faults(interval)

                    readings = []

                    for instance in self.instances:

                        instance.update_metrics()
                        instance.display_metrics()

                        readings.append({
                            "timestamp": timestamp,
                            "instance_id": instance.id,
                            "name": instance.name,
                            "instance_type": instance.instance_type,
                            "cpu": instance.cpu,
                            "memory": instance.memory,
                            "disk": instance.disk,
                            "network_in": instance.network_in,
                            "network_out": instance.network_out
                        })

                else:

                    readings = aws_source.get_metrics()

                    print(
                        f"AWS instances collected: {len(readings)}"
                    )

                self.save_metrics(readings)

                # Phase 9: verify recovery after remediation
                if source_name == "SIMULATOR":
                    for reading in readings:
                        verify_remediation(
                            reading,
                            self.remediation_pending,
                        )

                print(
                    "\\nMetrics successfully processed and saved."
                )

                interval += 1
                time.sleep(interval_seconds)

        except KeyboardInterrupt:

            print(
                "\\nCloudSentinel-AI Monitoring Stopped."
            )


# ==========================================
# PROGRAM ENTRY POINT
# ==========================================

if __name__ == "__main__":

    simulator = InfrastructureSimulator()
    simulator.run()
