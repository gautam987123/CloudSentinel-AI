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

    def get_metrics(self):

        readings = []

        end_time = datetime.now(timezone.utc)
        start_time = end_time - timedelta(minutes=30)

        try:
            paginator = self.ec2.get_paginator("describe_instances")

            for page in paginator.paginate():

                for reservation in page.get("Reservations", []):

                    for instance in reservation.get("Instances", []):

                        # Skip stopped or terminated instances when state is available.
                        state = instance.get("State", {}).get("Name")

                        if state is not None and state != "running":
                            continue

                        instance_id = instance["InstanceId"]

                        name = instance_id

                        for tag in instance.get("Tags", []):
                            if tag["Key"] == "Name":
                                name = tag["Value"]

                        metrics = {}

                        metric_statistics = {
                            "CPUUtilization": "Average",
                            "NetworkIn": "Sum",
                            "NetworkOut": "Sum"
                        }

                        for metric_name, statistic in metric_statistics.items():

                            try:
                                response = self.cloudwatch.get_metric_statistics(
                                    Namespace="AWS/EC2",
                                    MetricName=metric_name,
                                    Dimensions=[
                                        {
                                            "Name": "InstanceId",
                                            "Value": instance_id
                                        }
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

                            if datapoints:
                                latest = max(
                                    datapoints,
                                    key=lambda point: point["Timestamp"]
                                )
                                metrics[metric_name] = latest[statistic]
                            else:
                                metrics[metric_name] = None

                        reading = {
                            "timestamp": end_time.isoformat(timespec="seconds"),
                            "instance_id": instance_id,
                            "name": name,
                            "instance_type": instance["InstanceType"],
                            "cpu": metrics["CPUUtilization"],
                            "memory": None,
                            "disk": None,
                            "network_in": metrics["NetworkIn"],
                            "network_out": metrics["NetworkOut"]
                        }

                        readings.append(reading)

        except AWSCloudWatchError:
            raise

        except (BotoCoreError, ClientError) as error:
            raise AWSCloudWatchError(
                f"AWS EC2 collection failed in region {self.region}: {error}"
            ) from error

        return readings
