import sqlite3
import subprocess
import sys
import time
import signal
from pathlib import Path

DB_PATH = Path("backend/data/cloudsentinel.db")
TARGET = 20
POLL_SECONDS = 5

def completed_faults():
    with sqlite3.connect(DB_PATH) as db:
        return db.execute("""
            SELECT COUNT(*)
            FROM faults
            WHERE instance_id LIKE 'i-sim-%'
              AND end_time IS NOT NULL
        """).fetchone()[0]

if not DB_PATH.exists():
    raise SystemExit("Database not found. Run from the project root.")

baseline = completed_faults()
print(f"Existing completed simulator faults: {baseline}")
print(f"Target: {TARGET} new completed experiments")
print("Starting simulator. This may take around 20 minutes...\n", flush=True)

process = subprocess.Popen(
    [sys.executable, "-m", "backend.simulator.infrastructure"]
)

try:
    while True:
        time.sleep(POLL_SECONDS)

        if process.poll() is not None:
            raise RuntimeError(
                f"Simulator stopped unexpectedly (exit code {process.returncode})."
            )

        completed = completed_faults() - baseline
        print(f"\nCompleted new experiments: {completed}/{TARGET}", flush=True)

        if completed >= TARGET:
            print("\nTarget reached. Stopping simulator...", flush=True)
            process.send_signal(signal.SIGINT)
            process.wait(timeout=20)
            break

except KeyboardInterrupt:
    print("\nStopping experiment runner...", flush=True)
    if process.poll() is None:
        process.send_signal(signal.SIGINT)
        process.wait(timeout=20)

finally:
    if process.poll() is None:
        process.terminate()
        process.wait()

print("\nExperiment run finished.")
print(f"New completed experiments: {completed_faults() - baseline}")
