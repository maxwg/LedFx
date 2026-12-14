"""Read fresh, hardware-verified connection health from the local controller."""
from datetime import datetime
import json
from pathlib import Path
import time


def controller_health(config_dir, device_id, now=None):
    if not config_dir:
        return None
    try:
        receipt = json.loads((Path(config_dir)/"windows-controller-status.json").read_text(encoding="utf-8"))
        hardware = receipt.get("hardware", {}).get(device_id)
        if not hardware:
            return None
        age = (time.time() if now is None else now)-datetime.fromisoformat(hardware["checked"]).timestamp()
        worker_age = (time.time() if now is None else now)-datetime.fromisoformat(receipt["updated"]).timestamp()
        if not (-5 <= age <= 90 and -5 <= worker_age <= 90):
            return None
        fields = ("error", "recovery_error", "ip", "display_fps", "uptime_seconds", "wifi_rssi", "wifi_bssid", "wifi_channel",
                  "free_heap_bytes", "outage_count", "observed_reboots", "last_outage_seconds", "last_reconnected_at")
        return {"reachable": bool(hardware["online"]), "live": bool(hardware.get("live")),
                "checked_at": hardware["checked"], "age_seconds": round(max(0, age),1),
                **{key:hardware.get(key) for key in fields}}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
