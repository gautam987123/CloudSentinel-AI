# Phase 11 - AWS CloudWatch Agent Setup

## Metrics
- CPUUtilization: AWS/EC2
- NetworkIn and NetworkOut: AWS/EC2
- mem_used_percent: CWAgent
- disk_used_percent: CWAgent

Region: ap-south-1

## Installation
Install amazon-cloudwatch-agent on the EC2 instance using the official AWS instructions.

## Configuration
Use docs/cloudwatch-agent-config.json.

Start the agent using:

    sudo /opt/aws/amazon-cloudwatch-agent/bin/amazon-cloudwatch-agent-ctl -a fetch-config -m ec2 -c file:/path/to/cloudwatch-agent-config.json -s

Check status:

    sudo /opt/aws/amazon-cloudwatch-agent/bin/amazon-cloudwatch-agent-ctl -a status

## IAM permissions

EC2 instance role:
- cloudwatch:PutMetricData

CloudSentinel collector:
- ec2:DescribeInstances
- cloudwatch:GetMetricStatistics
- cloudwatch:ListMetrics

## CloudSentinel
Set METRIC_SOURCE = "AWS" and AWS_REGION = "ap-south-1" in backend/app/config.py.

Memory and disk require CloudWatch Agent. Without it, values return None.

Live AWS validation has not yet been performed.
