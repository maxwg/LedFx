"""Load Erdtree edits and preserve the active tree in startup settings."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import time
from datetime import datetime

import psutil
from scripts.windows_startup import ROOT, SETTINGS, CONFIG_DIR, api, launch_watchdog, ledfx_processes, wait_for_ledfx_exit


def controller_workers():
    script = os.path.normcase(str(ROOT / "scripts/windows_startup.py"))
    matches = []
    for process in psutil.process_iter(["cmdline", "exe", "ppid"]):
        args = process.info["cmdline"] or []
        if (len(args) == 3 and args[-1] == "--run"
                and os.path.normcase(args[1]) == script
                and Path(process.info["exe"] or "").name.lower() == "pythonw.exe"):
            matches.append(process)
    # Windows venv pythonw is a launcher plus worker. Stop the worker;
    # its launcher will exit naturally when its child exits.
    parents = {p.info["ppid"] for p in matches}
    return [p for p in matches if p.pid not in parents]


def main():
    settings = json.loads(SETTINGS.read_text(encoding="utf-8"))
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    shutil.copy2(SETTINGS, SETTINGS.with_name(f"windows-startup-before-erdtree-{stamp}.json"))
    shutil.copy2(CONFIG_DIR / "config.json", CONFIG_DIR / f"config-before-erdtree-{stamp}.json")
    virtuals = api(settings, "/api/virtuals")["virtuals"]
    devices = api(settings, "/api/devices")["devices"]
    updated = []
    for virtual_id, virtual in virtuals.items():
        effect = virtual.get("effect", {})
        if virtual.get("active") and effect.get("type") == "chromance_effect_erdtree":
            saved = json.loads(json.dumps(effect))
            saved.pop("name", None)
            saved["config"]["heat_amount"] = 1.0
            settings["day_effects"][virtual_id] = saved
            device_id = virtual.get("is_device")
            if device_id in devices:
                config = dict(devices[device_id]["config"])
                config["refresh_rate"] = 21
                api(settings, f"/api/devices/{device_id}", "PUT", {"config": config})
            updated.append(virtual_id)
    if not updated:
        raise RuntimeError("No active Erdtree virtual; nothing changed")

    # Pause the owned controller so it cannot relaunch during settings reload.
    maintenance = CONFIG_DIR / "windows-maintenance.json"
    maintenance.write_text(json.dumps({"expires": time.time()+120}), encoding="utf-8")
    servers = ledfx_processes(settings)
    workers = controller_workers()
    for process in workers:
        process.terminate()
        process.wait(5)
    try:
        temp = SETTINGS.with_suffix(".new")
        temp.write_text(json.dumps(settings, indent=2), encoding="utf-8")
        temp.replace(SETTINGS)
        api(settings, "/api/power", "POST", {"action": "shutdown"})
        # Need a fresh interpreter; API restart can retain cached effect modules.
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            try:
                api(settings, "/api/info")
            except Exception:
                break
            time.sleep(0.2)
        else:
            raise RuntimeError("LedFx did not exit after its shutdown request")
        wait_for_ledfx_exit(servers)
    finally:
        try:
            launch_watchdog()
        finally:
            maintenance.unlink(missing_ok=True)
    print("Reload requested; Erdtree with golden glow and red heat at 21 FPS:", updated)


if __name__ == "__main__":
    main()
