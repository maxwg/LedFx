"""Preserve the current look as a UI preset, then load Astra in a fresh process."""
import argparse
import json
import logging.handlers
from pathlib import Path
import subprocess
import time
from datetime import datetime

from scripts.reload_erdtree import controller_workers
from scripts.windows_startup import (ROOT, SETTINGS, CONFIG_DIR, api, lights_on, BLACK,
                                    wled_info, launch_watchdog, ledfx_processes, wait_for_ledfx_exit)
from ledfx.effects.chromance_effect_erdtree_astra import ChromanceErdtreeAstra

TREE = "wled-d9d5ab"
MAC = "4cebd6d9d5ab"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wander-amount", type=float)
    parser.add_argument("--color-variety", type=float)
    parser.add_argument("--calm-speech", action="store_true")
    parser.add_argument("--music", action="store_true")
    parser.add_argument("--living", action="store_true")
    parser.add_argument("--refresh-rate", type=int)
    args = parser.parse_args()
    settings = json.loads(SETTINGS.read_text(encoding="utf-8"))
    try:
        hardware = wled_info("wled.local")
    except OSError:
        fallback = settings.get("health_targets", {}).get(TREE, {}).get("fallback_ip")
        if not fallback:
            raise
        hardware = wled_info(fallback)
    if hardware.get("mac", "").lower() != MAC:
        raise RuntimeError("Expected physical tree not found; no configuration changed")
    virtuals = api(settings, "/api/virtuals")["virtuals"]
    current = virtuals[TREE]["effect"]
    if current["type"] == "chromance_effect_erdtree":
        preset = api(settings, f"/api/virtuals/{TREE}/presets", "POST",
                     {"name": "Erdtree before Astra 2026-10-12"})
        print("Saved previous UI preset:", preset["preset"]["name"])
    elif current["type"] != "chromance_effect_erdtree_astra":
        raise RuntimeError("Unexpected selected effect; preserve it before deploying")

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    SETTINGS.with_name(f"windows-startup-before-astra-{stamp}.json").write_text(
        SETTINGS.read_text(encoding="utf-8"), encoding="utf-8")
    selected = dict(current["config"]) if current["type"] == "chromance_effect_erdtree_astra" else {}
    if args.music:
        from ledfx.effects.erdtree_profiles import MUSIC_REACTIVE_CONFIG
        selected.update(MUSIC_REACTIVE_CONFIG)
    if args.living:
        from ledfx.effects.erdtree_profiles import LIVING_TREE_CONFIG
        selected.update(LIVING_TREE_CONFIG)
    if args.calm_speech:
        selected["calm_speech"] = True
    if args.wander_amount is not None:
        selected["wander_amount"] = args.wander_amount
    if args.color_variety is not None:
        selected["color_variety"] = args.color_variety
    astra = {"type": "chromance_effect_erdtree_astra",
             "config": ChromanceErdtreeAstra.schema()(selected)}
    settings["day_effects"] = {TREE: astra}
    settings["disabled_virtuals"] = ["wled"]
    settings["health_targets"] = {TREE: {
        "host": "wled.local", "mac": MAC, "virtual_id": TREE,
        "fallback_ip": hardware.get("ip")}}
    settings["on"], settings["off"] = "08:30", "21:30"
    config = dict(api(settings, "/api/devices")["devices"][TREE]["config"])
    if args.refresh_rate is not None:
        config["refresh_rate"] = args.refresh_rate

    maintenance = CONFIG_DIR / "windows-maintenance.json"
    maintenance.write_text(json.dumps({"expires": time.time()+120}), encoding="utf-8")
    servers = ledfx_processes(settings)
    for worker in controller_workers():
        worker.terminate()
        worker.wait(5)
    try:
        api(settings, f"/api/devices/{TREE}", "PUT", {"config": config})
        api(settings, "/api/virtuals/wled", "PUT", {"active": False})
        temp = SETTINGS.with_suffix(".new")
        temp.write_text(json.dumps(settings, indent=2), encoding="utf-8")
        temp.replace(SETTINGS)
        api(settings, "/api/power", "POST", {"action": "shutdown"})
        deadline = time.monotonic()+15
        while time.monotonic() < deadline:
            try:
                api(settings, "/api/info")
            except Exception:
                break
            time.sleep(.25)
        else:
            raise RuntimeError("LedFx did not exit; fresh module load not confirmed")
        wait_for_ledfx_exit(servers)
        # Edit persisted audio only after the server has finished saving on exit.
        config_path = CONFIG_DIR / "config.json"
        saved_config = json.loads(config_path.read_text(encoding="utf-8"))
        saved_config.setdefault("audio", {})["prefer_default_input"] = True
        config_temp = config_path.with_suffix(".new")
        config_temp.write_text(json.dumps(saved_config, indent=4), encoding="utf-8")
        config_temp.replace(config_path)
    finally:
        try:
            launch_watchdog()
        finally:
            maintenance.unlink(missing_ok=True)
    deadline = time.monotonic()+45
    last_error = None
    while time.monotonic() < deadline:
        try:
            snapshot = api(settings, "/api/virtuals")
            state = snapshot["virtuals"][TREE]
            expected = astra["type"] if lights_on(datetime.now()) else BLACK["type"]
            if state["active"] and state["effect"]["type"] == expected:
                info = wled_info(hardware.get("ip") or "wled.local")
                if info.get("live") and info.get("mac") == MAC:
                    print(json.dumps({"effect":state["effect"]["name"],"active":True,
                                      "wled_live":True,"protocol":info.get("lm"),
                                      "wled_fps":info.get("leds",{}).get("fps"),
                                      "old_alias_active":snapshot["virtuals"]["wled"]["active"]},indent=2))
                    return
        except Exception as error:
            last_error = str(error)
        time.sleep(1)
    raise RuntimeError("Astra startup not confirmed: "+str(last_error))


if __name__ == "__main__":
    main()
