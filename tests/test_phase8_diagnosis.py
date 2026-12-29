import json
import os
import tempfile
import unittest

from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch, Mock

from backend.app.database import database
from backend.app.ai import diagnosis


class TestPhase8Diagnosis(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test.db"

        self.db_patch = patch.object(database, "DB_PATH", self.db_path)
        self.db_patch.start()

        database.init_db()

    def tearDown(self):
        self.db_patch.stop()
        self.temp_dir.cleanup()

    def insert_memory_leak_readings(self):
        start = datetime(2026, 12, 4, tzinfo=timezone.utc)

        with database.get_connection() as conn:
            for i in range(12):
                timestamp = (
                    start + timedelta(minutes=5 * i)
                ).isoformat()

                memory = 40 + (i * 5)

                conn.execute(
                    """
                    INSERT INTO metrics (
                        timestamp, instance_id, name,
                        instance_type, cpu, memory, disk,
                        network_in, network_out
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        timestamp,
                        "test-memory-leak",
                        "Test Instance",
                        "t2.micro",
                        35,
                        memory,
                        50 + i,
                        1000,
                        2000,
                    ),
                )

    def test_memory_leak_forecast(self):
        self.insert_memory_leak_readings()

        with patch.object(
            diagnosis,
            "calculate_instance_cost",
            return_value={"status": "insufficient_history"},
        ):
            evidence = diagnosis.build_diagnosis_evidence(
                "test-memory-leak"
            )

        self.assertIsNotNone(evidence)

        memory_forecast = evidence["forecasts"]["memory"]

        self.assertGreater(
            memory_forecast["growth_rate_per_hour"], 0
        )
        self.assertIn("hours_to_full", memory_forecast)

        encoded = diagnosis.compact_evidence(evidence)

        self.assertLessEqual(
            len(encoded.encode("utf-8")), 1024
        )

    @patch("google.genai.Client")
    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"})
    @patch(
        "backend.app.ai.diagnosis.build_diagnosis_evidence"
    )
    def test_diagnosis_generation_and_cache(
        self, mock_evidence, mock_client
    ):
        mock_evidence.return_value = {
            "instance_id": "test-1",
            "latest": {"memory": 90},
        }

        fake_diagnosis = {
            "summary": "Memory usage is increasing.",
            "likely_causes": ["Memory leak is possible."],
            "recommended_actions": ["Investigate memory usage."],
            "urgency": "HIGH",
        }

        mock_response = Mock()
        mock_response.text = json.dumps(fake_diagnosis)

        mock_client.return_value.models.generate_content.return_value = (
            mock_response
        )

        first = diagnosis.generate_diagnosis("test-1")

        self.assertFalse(first["cached"])
        self.assertEqual(first["diagnosis"], fake_diagnosis)

        second = diagnosis.generate_diagnosis("test-1")

        self.assertTrue(second["cached"])
        self.assertEqual(second["diagnosis"], fake_diagnosis)

        # Gemini must only be called once for identical evidence.
        mock_client.assert_called_once()

    @patch("google.genai.Client")
    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"})
    @patch(
        "backend.app.ai.diagnosis.build_diagnosis_evidence"
    )
    def test_invalid_gemini_response(
        self, mock_evidence, mock_client
    ):
        mock_evidence.return_value = {
            "instance_id": "test-invalid",
            "latest": {"memory": 50},
        }

        mock_response = Mock()
        mock_response.text = "This is not valid JSON"

        mock_client.return_value.models.generate_content.return_value = (
            mock_response
        )

        with self.assertRaises(RuntimeError):
            diagnosis.generate_diagnosis("test-invalid")


if __name__ == "__main__":
    unittest.main()
