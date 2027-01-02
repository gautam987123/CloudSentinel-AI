import sqlite3
import csv
from pathlib import Path
from datetime import datetime

DB_PATH = "backend/data/cloudsentinel.db"
OUTPUT = Path("backend/evaluation/phase6_evaluation.csv")
EPISODE_GAP_SECONDS = 15

FAULT_METRICS = {
    "memory_leak": {"memory"},
    "cpu_runaway": {"cpu"},
    "disk_fill": {"disk"},
    "traffic_spike": {"network_in", "network_out"},
}

def parse_time(value):
    return datetime.fromisoformat(value)

def matches_metric(detector, metric, fault_type):
    if detector == "isolation_forest" and metric == "combined":
        return True
    return metric in FAULT_METRICS[fault_type]

with sqlite3.connect(DB_PATH) as db:
    db.row_factory = sqlite3.Row

    faults = db.execute("""
        SELECT id, instance_id, fault_type, start_time, end_time
        FROM faults
        WHERE instance_id LIKE 'i-sim-%'
          AND end_time IS NOT NULL
        ORDER BY end_time DESC
        LIMIT 20
    """).fetchall()

    faults = list(reversed(faults))

    if len(faults) < 20:
        raise SystemExit(
            f"Only {len(faults)} completed simulator faults found. "
            "Run run_20_experiments.py first."
        )

    first_time = min(parse_time(f["start_time"]) for f in faults)
    last_time = max(parse_time(f["end_time"]) for f in faults)

    events = db.execute("""
        SELECT detector, instance_id, metric, severity, timestamp
        FROM detector_events
    """).fetchall()

events = [
    dict(e) for e in events
    if first_time <= parse_time(e["timestamp"]) <= last_time
]

# Group repeated detections into alert episodes.
grouped = {}
for event in events:
    key = (event["detector"], event["instance_id"], event["metric"])
    grouped.setdefault(key, []).append(event)

episodes = []
for key, rows in grouped.items():
    rows.sort(key=lambda e: parse_time(e["timestamp"]))
    current = []

    for event in rows:
        if current:
            gap = (
                parse_time(event["timestamp"])
                - parse_time(current[-1]["timestamp"])
            ).total_seconds()

            if gap > EPISODE_GAP_SECONDS:
                episodes.append(current)
                current = []

        current.append(event)

    if current:
        episodes.append(current)

detectors = ["rules", "statistical", "isolation_forest"]
results = []

print(f"\nEVALUATING {len(faults)} COMPLETED FAULT EXPERIMENTS")
print(f"Grouped {len(events)} raw detections into {len(episodes)} alert episodes.")

for detector in detectors:
    detector_episodes = [
        ep for ep in episodes if ep[0]["detector"] == detector
    ]

    true_episodes = 0
    detected_faults = set()
    delays = []

    for episode in detector_episodes:
        episode_matched = False

        for fault in faults:
            if episode[0]["instance_id"] != fault["instance_id"]:
                continue

            start = parse_time(fault["start_time"])
            end = parse_time(fault["end_time"])

            matching_times = [
                parse_time(event["timestamp"])
                for event in episode
                if matches_metric(
                    detector, event["metric"], fault["fault_type"]
                )
                and start <= parse_time(event["timestamp"]) <= end
            ]

            if matching_times:
                episode_matched = True
                if fault["id"] not in detected_faults:
                    detected_faults.add(fault["id"])
                    delays.append((min(matching_times) - start).total_seconds())

        if episode_matched:
            true_episodes += 1

    total_episodes = len(detector_episodes)
    false_episodes = total_episodes - true_episodes
    precision = (
        true_episodes / total_episodes if total_episodes else 0.0
    )
    recall = len(detected_faults) / len(faults)
    avg_delay = sum(delays) / len(delays) if delays else None

    results.append({
        "detector": detector,
        "faults_detected": len(detected_faults),
        "total_faults": len(faults),
        "true_alert_episodes": true_episodes,
        "false_alert_episodes": false_episodes,
        "total_alert_episodes": total_episodes,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "average_detection_delay_seconds": (
            round(avg_delay, 2) if avg_delay is not None else ""
        ),
    })

    print(f"\n{detector.upper()}")
    print(f"Faults detected: {len(detected_faults)}/{len(faults)}")
    print(f"Alert episodes: {total_episodes}")
    print(f"True alert episodes: {true_episodes}")
    print(f"False alert episodes: {false_episodes}")
    print(f"Precision: {precision:.2%}")
    print(f"Recall: {recall:.2%}")
    print(
        f"Average detection delay: {avg_delay:.2f} seconds"
        if avg_delay is not None else "Average detection delay: N/A"
    )

with OUTPUT.open("w", newline="") as file:
    writer = csv.DictWriter(file, fieldnames=results[0].keys())
    writer.writeheader()
    writer.writerows(results)

print(f"\nCSV report saved to: {OUTPUT}")
