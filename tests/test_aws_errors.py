import unittest
from unittest.mock import MagicMock
from botocore.exceptions import ClientError, NoCredentialsError

from backend.app.sources.aws_cloudwatch import (
    AWSCloudWatchSource,
    AWSCloudWatchError
)


class TestAWSErrorHandling(unittest.TestCase):

    def setUp(self):
        self.ec2 = MagicMock()
        self.cloudwatch = MagicMock()

        self.source = AWSCloudWatchSource(
            ec2_client=self.ec2,
            cloudwatch_client=self.cloudwatch
        )

    def test_no_ec2_instances(self):
        paginator = MagicMock()
        paginator.paginate.return_value = [
            {"Reservations": []}
        ]
        self.ec2.get_paginator.return_value = paginator

        self.assertEqual(self.source.get_metrics(), [])

    def test_ec2_api_failure(self):
        self.ec2.get_paginator.side_effect = ClientError(
            {"Error": {"Code": "AccessDenied", "Message": "Denied"}},
            "DescribeInstances"
        )

        with self.assertRaises(AWSCloudWatchError):
            self.source.get_metrics()

    def test_cloudwatch_api_failure(self):
        paginator = MagicMock()
        paginator.paginate.return_value = [
            {"Reservations": [{"Instances": [{
                "InstanceId": "i-test-001",
                "InstanceType": "t2.micro",
                "State": {"Name": "running"}
            }]}]}
        ]
        self.ec2.get_paginator.return_value = paginator

        self.cloudwatch.get_metric_statistics.side_effect = ClientError(
            {"Error": {"Code": "AccessDenied", "Message": "Denied"}},
            "GetMetricStatistics"
        )

        with self.assertRaises(AWSCloudWatchError):
            self.source.get_metrics()

    def test_missing_credentials(self):
        self.ec2.get_paginator.side_effect = NoCredentialsError()

        with self.assertRaises(AWSCloudWatchError):
            self.source.get_metrics()


if __name__ == "__main__":
    unittest.main()
