"""Briefly exercise night output, then restore actual scheduled state."""
import json
from datetime import datetime
from scripts.windows_startup import SETTINGS, api, apply_hours, lights_on, managed_virtuals

if __name__ == "__main__":
    settings = json.loads(SETTINGS.read_text(encoding="utf-8"))
    virtuals = api(settings, "/api/virtuals")
    print("Before:", {k: v.get("effect", {}).get("type") for k, v in virtuals["virtuals"].items()})
    try:
        apply_hours(settings, False, virtuals)
        night = api(settings, "/api/virtuals")
        assert all(v["effect"]["type"] == "singleColor" and
                   v["effect"]["config"]["color"] == "#000000"
                   for vid, v in night["virtuals"].items()
                   if vid in managed_virtuals(settings, False, virtuals))
        print("Night: all managed/active virtuals black; LedFx still running:", api(settings, "/api/info")["version"])
    finally:
        apply_hours(settings, lights_on(datetime.now(), settings["on"], settings["off"]),
                    api(settings, "/api/virtuals"))
    print("Restored:", {k: v.get("effect", {}).get("type") for k, v in api(settings, "/api/virtuals")["virtuals"].items()})
