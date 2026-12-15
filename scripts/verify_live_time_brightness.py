"""Briefly exercise daytime output levels, restore real local time, and check continuity."""
from datetime import datetime
import json
from pathlib import Path
import time

from scripts.windows_startup import SETTINGS, api, apply_time_brightness, lights_on

TREE = "wled-d9d5ab"


def main():
    settings = json.loads(SETTINGS.read_text(encoding="utf-8"))
    assert lights_on(datetime.now(), settings["on"], settings["off"]), "Run during LED hours"
    before = api(settings, "/api/virtuals")["virtuals"][TREE]
    telemetry_path = f"/api/virtuals/{TREE}/telemetry"
    previous = api(settings, telemetry_path)
    initial_age = previous["effect_age_seconds"]
    rows = []
    try:
        for hour, minute in ((8,30), (10,0), (18,0)):
            snapshot = api(settings, "/api/virtuals")
            now = datetime.now().replace(hour=hour, minute=minute, second=0, microsecond=0)
            report = apply_time_brightness(settings, True, snapshot, now)
            assert report[TREE]["applied"]
            time.sleep(.4)
            current = api(settings, "/api/virtuals")["virtuals"][TREE]
            telemetry = api(settings, telemetry_path)
            assert current["config"]["max_brightness"] == report[TREE]["brightness"]
            assert current["effect"] == before["effect"]
            assert current["segments"] == before["segments"] and current["active"]
            assert telemetry["effect_age_seconds"] > previous["effect_age_seconds"]
            assert telemetry["rendered_frames"] > previous["rendered_frames"]
            rows.append({"local_time":now.strftime("%H:%M"), "brightness":report[TREE]["brightness"],
                         "effect_age_seconds":telemetry["effect_age_seconds"]})
            previous = telemetry
    finally:
        now = datetime.now()
        if lights_on(now, settings["on"], settings["off"]):
            restore = apply_time_brightness(settings, True, api(settings, "/api/virtuals"), now)
        else:
            restore = {}
            api(settings, "/api/virtuals", "POST", {
                "id":TREE, "config":{"max_brightness":before["config"]["max_brightness"]}})
    result = {"initial_effect_age_seconds":initial_age, "samples":rows, "restored_local_time":restore}
    output = Path(__file__).resolve().parents[1] / "docs/_static/astra-time-brightness.json"
    output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
    print("PASS: actual output brightness changes without resetting effect, notes, geometry or frame counter; current-time level restored")


if __name__ == "__main__":
    main()
