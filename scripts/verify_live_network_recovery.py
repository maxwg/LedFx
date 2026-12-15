"""Exercise a healthy transport reconnect and controller-worker restart without resetting Astra."""
import json
from pathlib import Path
import time

from scripts.windows_startup import (
    CONFIG_DIR, SETTINGS, api, controller_workers, wled_info,
)

TREE = "wled-d9d5ab"


def main():
    settings = json.loads(SETTINGS.read_text(encoding="utf-8"))
    telemetry_path = f"/api/virtuals/{TREE}/telemetry"
    before = api(settings, telemetry_path)
    assert before["living_tree"]
    api(settings, f"/api/devices/{TREE}", "POST")
    time.sleep(0.3)
    reconnect = api(settings, telemetry_path)
    assert reconnect["effect_age_seconds"] > before["effect_age_seconds"]
    assert reconnect["rendered_frames"] > before["rendered_frames"]

    workers = controller_workers()
    assert len(workers) == 1, "Expected exactly one owned controller worker"
    old_pid = workers[0].pid
    workers[0].terminate()
    workers[0].wait(10)
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline:
        time.sleep(1)
        status = json.loads((CONFIG_DIR / "windows-controller-status.json").read_text())
        if status["pid"] != old_pid and status.get("state") == "running":
            break
    else:
        raise AssertionError("Watchdog did not restore the controller")

    after = api(settings, telemetry_path)
    assert after["effect_age_seconds"] > reconnect["effect_age_seconds"]
    assert after["rendered_frames"] > reconnect["rendered_frames"]
    assert after["frame_delivery"]["gaps_over_100ms"] == 0
    health = after["controller_health"]
    assert health["reachable"] and health["live"] and not health["recovery_error"]
    hardware = wled_info(health["ip"])
    assert hardware["mac"] == "4cebd6d9d5ab" and hardware["live"]
    device = api(settings, "/api/devices")["devices"][TREE]
    assert device["online"] and device["controller_health"]["reachable"]
    result = {
        "old_controller_pid": old_pid,
        "new_controller_pid": status["pid"],
        "effect_ages": [row["effect_age_seconds"] for row in (before, reconnect, after)],
        "rendered_frames": [row["rendered_frames"] for row in (before, reconnect, after)],
        "frame_delivery": after["frame_delivery"],
        "controller_health": health,
    }
    output = Path(__file__).resolve().parents[1] / "docs/_static/astra-network-recovery.json"
    output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
    print("PASS: healthy reconnect and independent watchdog recovery preserve animation phase and frame cadence")


if __name__ == "__main__":
    main()
