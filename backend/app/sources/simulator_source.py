from datetime import datetime, timezone

from backend.app.sources.metric_source import MetricSource
from backend.simulator.infrastructure import InfrastructureSimulator


class SimulatorSource(MetricSource):

    def __init__(self):
        self.simulator = InfrastructureSimulator()
        self.simulator.create_infrastructure()
        self.first_reading = True

    def get_metrics(self):

        if not self.first_reading:
            for instance in self.simulator.instances:
                instance.update_metrics()
                instance.validate()

        self.first_reading = False

        timestamp = datetime.now(timezone.utc).isoformat(
            timespec="seconds"
        )

        readings = []

        for instance in self.simulator.instances:

            reading = {
                "timestamp": timestamp,
                "instance_id": instance.id,
                "name": instance.name,
                "instance_type": instance.instance_type,
                "cpu": instance.cpu,
                "memory": instance.memory,
                "disk": instance.disk,
                "network_in": instance.network_in,
                "network_out": instance.network_out
            }

            readings.append(reading)

        return readings