import time
import threading

from backend.app.container.engine import (
    check_container_health,
    automatic_container_recovery,
)


CHECK_INTERVAL = 10
RECOVERY_COOLDOWN = 60
MAX_RECOVERY_ATTEMPTS = 3


def start_monitor(stop_event=None):

    print("=" * 50)
    print("CLOUDSENTINEL CONTINUOUS CONTAINER MONITOR")
    print("=" * 50)
    print("Monitoring: cs-server-01")
    print(f"Check interval: {CHECK_INTERVAL} seconds")
    print(f"Recovery cooldown: {RECOVERY_COOLDOWN} seconds")
    print(f"Maximum attempts: {MAX_RECOVERY_ATTEMPTS}")
    print("=" * 50)

    attempts = 0
    last_attempt = 0

    if stop_event is None:
        stop_event = threading.Event()

    while not stop_event.is_set():
        try:
            healthy = check_container_health()

            if healthy:
                print("[HEALTHY] Container service is running.")
                attempts = 0
                last_attempt = 0

            else:
                print("[ALERT] HTTP service is DOWN.")

                current_time = time.monotonic()

                if attempts >= MAX_RECOVERY_ATTEMPTS:
                    print("[STOPPED] Maximum recovery attempts reached.")

                elif current_time - last_attempt >= RECOVERY_COOLDOWN:
                    attempts += 1
                    last_attempt = current_time

                    print(
                        f"[AI RECOVERY] Attempt "
                        f"{attempts}/{MAX_RECOVERY_ATTEMPTS}"
                    )

                    result = automatic_container_recovery()

                    print("[RESULT]", result)

                    if check_container_health():
                        print("[SUCCESS] Service recovered!")
                        attempts = 0
                        last_attempt = 0

                else:
                    remaining = int(
                        RECOVERY_COOLDOWN -
                        (current_time - last_attempt)
                    )
                    print(
                        f"[COOLDOWN] Waiting approximately "
                        f"{remaining} seconds."
                    )

            stop_event.wait(CHECK_INTERVAL)

        except Exception as error:
            print("[ERROR]", error)
            stop_event.wait(CHECK_INTERVAL)

    print("[STOPPED] CloudSentinel monitor stopped.")


if __name__ == "__main__":
    try:
        start_monitor()
    except KeyboardInterrupt:
        print("\n[STOPPED] CloudSentinel monitor interrupted.")
