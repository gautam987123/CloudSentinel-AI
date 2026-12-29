import unittest
from unittest.mock import MagicMock

from backend.app.sources.aws_cloudwatch import AWSCloudWatchSource


class TestAWSCloudWatchSource(unittest.TestCase):

    def setUp(self):

        self.ec2 = MagicMock()
        self.cloudwatch = MagicMock()

        paginator = MagicMock()
        paginator.paginate.return_value = [
            {
                "Reservations": [
                    {
                        "Instances": [
                            {
                                "InstanceId": "i-test-001",
                                "InstanceType": "t2.micro",
                                "Tags": [
                                    {"Key": "Name", "Value": "Test-Server"}
                                ]
                            }
                        ]
                    }
                ]
            }
        ]

        self.ec2.get_paginator.return_value = paginator

        self.source = AWSCloudWatchSource(
            region="ap-south-1",
            ec2_client=self.ec2,
            cloudwatch_client=self.cloudwatch
        )

    def test_collects_ec2_metrics(self):

        def metric_response(**kwargs):
            values = {
                "CPUUtilization": 45.5,
                "NetworkIn": 100000,
                "NetworkOut": 200000
            }

            metric = kwargs["MetricName"]
            statistic = kwargs["Statistics"][0]

            return {
                "Datapoints": [
                    {
                        "Timestamp": self._timestamp(),
                        statistic: values[metric]
                    }
                ]
            }

        self.cloudwatch.get_metric_statistics.side_effect = metric_response

        readings = self.source.get_metrics()

        self.assertEqual(len(readings), 1)

        reading = readings[0]

        self.assertEqual(reading["instance_id"], "i-test-001")
        self.assertEqual(reading["name"], "Test-Server")
        self.assertEqual(reading["cpu"], 45.5)
        self.assertEqual(reading["network_in"], 100000)
        self.assertEqual(reading["network_out"], 200000)

        self.assertIsNone(reading["memory"])
        self.assertIsNone(reading["disk"])

    def test_missing_cloudwatch_data_returns_none(self):

        self.cloudwatch.get_metric_statistics.return_value = {
            "Datapoints": []
        }

        readings = self.source.get_metrics()

        reading = readings[0]

        self.assertIsNone(reading["cpu"])
        self.assertIsNone(reading["network_in"])
        self.assertIsNone(reading["network_out"])

    def test_correct_statistics_are_requested(self):

        self.cloudwatch.get_metric_statistics.return_value = {
            "Datapoints": []
        }

        self.source.get_metrics()

        calls = self.cloudwatch.get_metric_statistics.call_args_list

        requested = {
            call.kwargs["MetricName"]: call.kwargs["Statistics"][0]
            for call in calls
        }

        self.assertEqual(requested["CPUUtilization"], "Average")
        self.assertEqual(requested["NetworkIn"], "Sum")
        self.assertEqual(requested["NetworkOut"], "Sum")

    def _timestamp(self):
        from datetime import datetime, timezone
        return datetime.now(timezone.utc)


if __name__ == "__main__":
    unittest.main()
