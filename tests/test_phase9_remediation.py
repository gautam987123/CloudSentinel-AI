import unittest
from unittest.mock import patch

from backend.app.remediation.engine import (
    execute_remediation,
    verify_remediation,
)


class FakeInstance:
    def __init__(self, instance_id, fault):
        self.id = instance_id
        self.active_fault = fault

    def stop_fault(self):
        self.active_fault = None


class TestPhase9Remediation(unittest.TestCase):

    @patch("backend.app.remediation.engine.save_remediation", return_value=1)
    def test_cpu_fault_remediation(self, save):
        instance = FakeInstance("i-sim-0001", "cpu_runaway")
        alert = {
            "metric": "cpu",
            "severity": "CRITICAL",
        }
        pending = {}

        result = execute_remediation(instance, alert, pending)

        self.assertTrue(result)
        self.assertIsNone(instance.active_fault)
        self.assertIn(("i-sim-0001", "cpu"), pending)
        save.assert_called_once()

    def test_mismatched_fault_is_not_stopped(self):
        instance = FakeInstance("i-sim-0001", "memory_leak")
        alert = {"metric": "cpu", "severity": "CRITICAL"}

        result = execute_remediation(instance, alert, {})

        self.assertFalse(result)
        self.assertEqual(instance.active_fault, "memory_leak")

    def test_unsupported_alert_is_blocked(self):
        instance = FakeInstance("i-sim-0001", "cpu_runaway")
        alert = {"metric": "network", "severity": "CRITICAL"}

        result = execute_remediation(instance, alert, {})

        self.assertFalse(result)

    @patch("backend.app.remediation.engine.update_remediation_status")
    def test_recovery_is_verified(self, update):
        pending = {
            ("i-sim-0001", "cpu"): {
                "id": 1,
                "action": "stop_cpu_runaway",
                "checks": 0,
            }
        }

        reading = {
            "instance_id": "i-sim-0001",
            "cpu": 40,
            "memory": 40,
            "disk": 40,
        }

        verify_remediation(reading, pending)

        update.assert_called_once()
        self.assertEqual(update.call_args.args[1], "VERIFIED")
        self.assertNotIn(("i-sim-0001", "cpu"), pending)

    @patch("backend.app.remediation.engine.update_remediation_status")
    def test_failed_recovery_becomes_unverified(self, update):
        pending = {
            ("i-sim-0001", "cpu"): {
                "id": 1,
                "action": "stop_cpu_runaway",
                "checks": 0,
            }
        }

        reading = {
            "instance_id": "i-sim-0001",
            "cpu": 95,
            "memory": 40,
            "disk": 40,
        }

        for _ in range(12):
            verify_remediation(reading, pending)

        update.assert_called_once()
        self.assertEqual(update.call_args.args[1], "UNVERIFIED")
        self.assertNotIn(("i-sim-0001", "cpu"), pending)


if __name__ == "__main__":
    unittest.main()
