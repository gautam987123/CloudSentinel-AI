import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.cost.calculator import calculate_instance_cost
from backend.app.cost.pricing import get_monthly_price


client = TestClient(app)


class TestPhase7CostCalculator(unittest.TestCase):

    @patch("backend.app.cost.calculator.get_instance_metrics")
    def test_underutilized_instance(self, mock_metrics):
        mock_metrics.return_value = {
            "instance_type": "t2.medium",
            "average_cpu": 10,
            "average_memory": 15,
            "readings_count": 100,
            "sufficient_history": True
        }

        result = calculate_instance_cost("test-1")

        self.assertEqual(result["status"], "underutilized")
        self.assertEqual(result["potential_monthly_saving"], 17.28)
        self.assertIn("t2.small", result["recommendation"])

    @patch("backend.app.cost.calculator.get_instance_metrics")
    def test_overloaded_instance(self, mock_metrics):
        mock_metrics.return_value = {
            "instance_type": "t2.medium",
            "average_cpu": 90,
            "average_memory": 60,
            "readings_count": 100,
            "sufficient_history": True
        }

        result = calculate_instance_cost("test-2")

        self.assertEqual(result["status"], "overloaded")
        self.assertEqual(
            result["estimated_additional_monthly_cost"], 34.56
        )
        self.assertIn("t2.large", result["recommendation"])

    @patch("backend.app.cost.calculator.get_instance_metrics")
    def test_normal_utilization(self, mock_metrics):
        mock_metrics.return_value = {
            "instance_type": "t2.medium",
            "average_cpu": 45,
            "average_memory": 50,
            "readings_count": 100,
            "sufficient_history": True
        }

        result = calculate_instance_cost("test-3")

        self.assertEqual(result["status"], "normal")
        self.assertEqual(result["potential_monthly_saving"], 0)
        self.assertEqual(
            result["estimated_additional_monthly_cost"], 0
        )

    @patch("backend.app.cost.calculator.get_instance_metrics")
    def test_insufficient_history(self, mock_metrics):
        mock_metrics.return_value = {
            "instance_type": "t2.medium",
            "average_cpu": 10,
            "average_memory": 15,
            "readings_count": 10,
            "sufficient_history": False
        }

        result = calculate_instance_cost("test-4")

        self.assertEqual(result["status"], "insufficient_history")
        self.assertEqual(result["potential_monthly_saving"], 0)

    @patch("backend.app.cost.calculator.get_instance_metrics")
    def test_downtime_cost(self, mock_metrics):
        mock_metrics.return_value = {
            "instance_type": "t2.medium",
            "average_cpu": 45,
            "average_memory": 50,
            "readings_count": 100,
            "sufficient_history": True
        }

        result = calculate_instance_cost(
            "test-5",
            estimated_hours_at_risk=2
        )

        self.assertEqual(result["estimated_downtime_cost"], 200)
        self.assertEqual(
            result["assumptions"]["estimated_hours_at_risk"], 2
        )

    @patch("backend.app.cost.calculator.get_instance_metrics")
    def test_unknown_instance(self, mock_metrics):
        mock_metrics.return_value = None

        result = calculate_instance_cost("missing-instance")

        self.assertIsNone(result)


class TestPhase7API(unittest.TestCase):

    def test_health_endpoint(self):
        response = client.get("/health")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "healthy")

    def test_cost_endpoint_unknown_instance(self):
        response = client.get("/instances/i-sim-9999/cost")

        self.assertEqual(response.status_code, 404)

    def test_cost_endpoint_negative_downtime(self):
        response = client.get(
            "/instances/i-sim-0001/cost",
            params={"estimated_hours_at_risk": -2}
        )

        self.assertEqual(response.status_code, 422)

    def test_metrics_endpoint_invalid_hours(self):
        response = client.get(
            "/instances/i-sim-0001/metrics",
            params={"hours": 0}
        )

        self.assertEqual(response.status_code, 422)


class TestPhase7Pricing(unittest.TestCase):

    def test_monthly_prices(self):
        self.assertAlmostEqual(get_monthly_price("t2.micro"), 8.64)
        self.assertAlmostEqual(get_monthly_price("t2.small"), 17.28)
        self.assertAlmostEqual(get_monthly_price("t2.medium"), 34.56)
        self.assertAlmostEqual(get_monthly_price("t2.large"), 69.12)


if __name__ == "__main__":
    unittest.main(verbosity=2)
