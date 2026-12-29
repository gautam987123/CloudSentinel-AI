from datetime import datetime, timedelta, timezone

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from backend.app.sources.metric_source import MetricSource


class AWSCloudWatchError(RuntimeError):
    pass


class AWSCloudWatchSource(MetricSource):

    def __init__(
        self,
        region="ap-south-1",
        ec2_client=None,
        cloudwatch_client=None
    ):
        self.region = region

        self.ec2 = (
            ec2_client if ec2_client is not None
            else boto3.client("ec2", region_name=region)
        )

        self.cloudwatch = (
            cloudwatch_client if cloudwatch_client is not None
            else boto3.client("cloudwatch", region_name=region)
        )

    def _get_ec2_metric(
        self, instance_id, metric_name, statistic, start_time, end_time
    ):
        try:
            response = self.cloudwatch.get_metric_statistics(
                Namespace="AWS/EC2",
                MetricName=metric_name,
                Dimensions=[
                    {"Name": "InstanceId", "Value": instance_id}
                ],
                StartTime=start_time,
                EndTime=end_time,
                Period=300,
                Statistics=[statistic]
            )

        except (BotoCoreError, ClientError) as error:
            raise AWSCloudWatchError(
                f"CloudWatch failed for {instance_id}, "
                f"metric {metric_name}: {error}"
            ) from error

        datapoints = response.get("Datapoints", [])

        if not datapoints:
            return None

        latest = max(
            datapoints,
            key=lambda point: point["Timestamp"]
        )

        return latest[statistic]

    def _get_agent_metric(
        self, instance_id, metric_name, start_time, end_time
    ):
        values = []
        next_token = None

        try:
            while True:
                arguments = {
                    "Namespace": "CWAgent",
                    "MetricName": metric_name,
                    "Dimensions": [
                        {"Name": "InstanceId", "Value": instance_id}
                    ]
                }

                if next_token:
                    arguments["NextToken"] = next_token

                response = self.cloudwatch.list_metrics(**arguments)

                for metric in response.get("Metrics", []):
                    dimensions = metric.get("Dimensions", [])

                    try:
                        datapoints_response = (
                            self.cloudwatch.get_metric_statistics(
                                Namespace="CWAgent",
                                MetricName=metric_name,
                                Dimensions=dimensions,
                                StartTime=start_time,
                                EndTime=end_time,
                                Period=300,
                                Statistics=["Average"]
                            )
                        )

                    except (BotoCoreError, ClientError) as error:
                        raise AWSCloudWatchError(
                            f"CloudWatch Agent failed for {instance_id}, "
                            f"metric {metric_name}: {error}"
                        ) from error

                    datapoints = datapoints_response.get("Datapoints", [])

                    if datapoints:
                        latest = max(
                            datapoints,
                            key=lambda point: point["Timestamp"]
                        )
                        values.append(latest["Average"])

                next_token = response.get("NextToken")

                # Only continue pagination with a real AWS token.
                if not isinstance(next_token, str) or not next_token:
                    break

        except AWSCloudWatchError:
            raise

        except (BotoCoreError, ClientError) as error:
            raise AWSCloudWatchError(
                f"CloudWatch Agent metric discovery failed for "
                f"{instance_id}, metric {metric_name}: {error}"
            ) from error

        # For disk, the highest mount-point usage is the most useful
        # value for detecting a nearly full filesystem.
        return max(values) if values else None

    def get_metrics(self):

        readings = []

        end_time = datetime.now(timezone.utc)
        start_time = end_time - timedelta(minutes=30)

        try:
            paginator = self.ec2.get_paginator("describe_instances")

            for page in paginator.paginate():

                for reservation in page.get("Reservations", []):

                    for instance in reservation.get("Instances", []):

                        state = instance.get("State", {}).get("Name")

                        if state is not None and state != "running":
                            continue

                        instance_id = instance["InstanceId"]

                        name = instance_id

                        for tag in instance.get("Tags", []):
                            if tag["Key"] == "Name":
                                name = tag["Value"]

                        cpu = self._get_ec2_metric(
                            instance_id,
                            "CPUUtilization",
                            "Average",
                            start_time,
                            end_time
                        )

                        network_in = self._get_ec2_metric(
                            instance_id,
                            "NetworkIn",
                            "Sum",
                            start_time,
                            end_time
                        )

                        network_out = self._get_ec2_metric(
                            instance_id,
                            "NetworkOut",
                            "Sum",
                            start_time,
                            end_time
                        )

                        memory = self._get_agent_metric(
                            instance_id,
                            "mem_used_percent",
                            start_time,
                            end_time
                        )

                        disk = self._get_agent_metric(
                            instance_id,
                            "disk_used_percent",
                            start_time,
                            end_time
                        )

                        reading = {
                            "timestamp": end_time.isoformat(timespec="seconds"),
                            "instance_id": instance_id,
                            "name": name,
                            "instance_type": instance["InstanceType"],
                            "cpu": cpu,
                            "memory": memory,
                            "disk": disk,
                            "network_in": network_in,
                            "network_out": network_out
                        }

                        readings.append(reading)

        except AWSCloudWatchError:
            raise

        except (BotoCoreError, ClientError) as error:
            raise AWSCloudWatchError(
                f"AWS EC2 collection failed in region "
                f"{self.region}: {error}"
            ) from error

        return readings
