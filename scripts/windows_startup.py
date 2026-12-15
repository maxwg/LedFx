"""Hidden sign-in startup and local-time LED hours; no Task Scheduler."""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import getpass
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import subprocess
import sys
import time
import psutil
from datetime import datetime, time as wall_time
from urllib.request import Request, ProxyHandler, build_opener
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
CONFIG_DIR = Path(os.environ.get("APPDATA", str(Path.home()))) / ".ledfx"
SETTINGS = CONFIG_DIR / "windows-startup.json"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "LedFx Erdtree"
LOG = logging.getLogger("ledfx_startup")
BLACK = {"type": "singleColor", "config": {
    "color": "#000000", "background_color": "#000000",
    "background_brightness": 0.0, "brightness": 1.0,
    "modulate": False, "blur": 0.0, "mirror": False, "flip": False,
}}
HTTP = build_opener(ProxyHandler({}))


def lights_on(now, start="08:30", end="21:30"):
    start_t = wall_time.fromisoformat(start)
    end_t = wall_time.fromisoformat(end)
    current = now.time().replace(tzinfo=None)
    if start_t < end_t:
        return start_t <= current < end_t
    return current >= start_t or current < end_t


def api(settings, path, method="GET", body=None):
    payload = None if body is None else json.dumps(body).encode()
    req = Request(f"http://127.0.0.1:{settings['port']}" + path,
                  data=payload, method=method,
                  headers={"Content-Type": "application/json"})
    with HTTP.open(req, timeout=5) as response:
        data = json.load(response)
    if data.get("status") == "failed":
        raise RuntimeError(f"LedFx API failed: {data}")
    return data


def time_of_day_brightness(now, schedule):
    """Interpolate local-time levels with gentle starts/stops at each anchor."""
    def seconds(value):
        return value.hour * 3600 + value.minute * 60 + value.second + value.microsecond / 1e6

    points = [(seconds(wall_time.fromisoformat(point["time"])), float(point["brightness"]))
              for point in schedule["points"]]
    if (not points or any(not 0 <= level <= 1 for _, level in points)
            or any(right[0] <= left[0] for left, right in zip(points, points[1:]))):
        raise ValueError("Brightness points need increasing local times and levels from 0 to 1")
    current = seconds(now.time())
    if current <= points[0][0]:
        return points[0][1]
    for (start, low), (end, high) in zip(points, points[1:]):
        if current <= end:
            fraction = (current - start) / (end - start)
            eased = fraction * fraction * (3 - 2 * fraction)
            return low + (high - low) * eased
    return points[-1][1]


def apply_time_brightness(settings, on, virtuals, now=None):
    """Adjust only the output gain, leaving effect, notes and transport alive."""
    schedule = settings.get("brightness_schedule", {})
    if not on or not schedule or not schedule.get("enabled", True):
        return {}
    # Half-percent changes avoid needless API/config writes for invisible changes.
    level = round(round(time_of_day_brightness(now or datetime.now(), schedule) / .005) * .005, 3)
    targets = managed_virtuals(settings, True, virtuals)
    if "virtual_ids" in schedule:
        targets &= set(schedule["virtual_ids"])
    result = {}
    for vid in sorted(targets):
        virtual = virtuals["virtuals"].get(vid, {})
        effect = virtual.get("effect") or {}
        if not virtual.get("active") or not effect:
            continue
        # Never brighten a leftover night blackout while daytime setup retries.
        if effect.get("type") == BLACK["type"] and effect.get("config", {}).get("color") == "#000000":
            continue
        changed = abs(float(virtual.get("config", {}).get("max_brightness", 1)) - level) > .0005
        result[vid] = {"brightness": level, "updated": False, "applied": True}
        if changed:
            try:
                api(settings, "/api/virtuals", "POST", {
                    "id": vid, "config": {"max_brightness": level}})
                result[vid]["updated"] = True
            except Exception as exc:
                result[vid]["applied"] = False
                LOG.warning("Cannot apply time-of-day brightness to %s: %s", vid, exc)
    return result


def managed_virtuals(settings, on, virtuals):
    disabled = set(settings.get("disabled_virtuals", []))
    managed = set(settings.get("day_effects", {}))
    if not on:
        managed.update(vid for vid, value in virtuals["virtuals"].items()
                       if value.get("active"))
    return managed - disabled


def hours_need_apply(settings, on, virtuals):
    values = virtuals["virtuals"]
    if any(values.get(vid, {}).get("active")
           for vid in settings.get("disabled_virtuals", [])):
        return True
    managed = managed_virtuals(settings, on, virtuals)
    if managed and virtuals.get("paused"):
        return True
    for vid in managed:
        value = values.get(vid, {})
        effect = value.get("effect", {})
        if not value.get("active") or not effect:
            return True
        if not on and (effect.get("type") != BLACK["type"] or
                       effect.get("config", {}).get("color") != "#000000"):
            return True
    return False


def can_adopt_output(settings, on, virtuals):
    """A controller-worker restart should preserve an already-correct animation."""
    if hours_need_apply(settings, on, virtuals):
        return False
    if on:
        for vid, desired in settings.get("day_effects", {}).items():
            current = virtuals["virtuals"].get(vid, {}).get("effect", {})
            # A leftover night blackout must still become the daytime effect.
            if current.get("type") == BLACK["type"] and desired.get("type") != BLACK["type"]:
                return False
    return True


def apply_hours(settings, on, virtuals, transition=True):
    """Keep black output active at night so WLED cannot revert to a preset."""
    success = True
    values = virtuals["virtuals"]
    for virtual_id in settings.get("disabled_virtuals", []):
        if values.get(virtual_id, {}).get("active"):
            try:
                api(settings, f"/api/virtuals/{quote(virtual_id, safe='')}",
                    "PUT", {"active": False})
            except Exception as exc:
                LOG.warning("Cannot disable virtual %s: %s", virtual_id, exc)
                success = False
    managed = managed_virtuals(settings, on, virtuals)
    if managed and virtuals.get("paused"):
        try:
            api(settings, "/api/virtuals", "PUT")  # Toggles global pause.
        except Exception as exc:
            LOG.warning("Cannot resume LED output: %s", exc)
            success = False
    for virtual_id in sorted(managed):
        virtual = values.get(virtual_id)
        if virtual is None:
            LOG.warning("Managed virtual %s is missing", virtual_id)
            success = False
            continue
        effect = settings["day_effects"].get(virtual_id) if on else BLACK
        current = virtual.get("effect", {})
        needs_effect = transition or not current or not virtual.get("active")
        if not on:
            needs_effect |= (current.get("type") != BLACK["type"] or
                             current.get("config", {}).get("color") != "#000000")
        try:
            path = f"/api/virtuals/{quote(virtual_id, safe='')}"
            if effect and needs_effect:
                api(settings, path + "/effects", "POST", effect)
            if not virtual.get("active") or needs_effect:
                api(settings, path, "PUT", {"active": True})
        except Exception as exc:
            LOG.warning("Cannot apply LED hours to %s: %s", virtual_id, exc)
            success = False
    if transition:
        LOG.info("LED hours: %s", "on / daytime effects" if on else "off / black output")
    return success


def wled_info(host):
    with HTTP.open(f"http://{host}/json/info", timeout=3) as response:
        return json.load(response)


def check_health(settings, on, virtuals, state, now=None):
    """Verify identity before bounded recovery of a WLED losing live input."""
    now = time.monotonic() if now is None else now
    success = True
    managed = managed_virtuals(settings, on, virtuals)
    for device_id, target in settings.get("health_targets", {}).items():
        virtual_id = target.get("virtual_id")
        if virtual_id not in managed or virtual_id not in virtuals["virtuals"]:
            continue
        history = state.setdefault(device_id, {"poll": -1000.0, "recover": -1000.0})
        interval = 10 if history.get("consecutive_failures", 0) else 30
        if now - history["poll"] < interval:
            success &= history.get("online") is not False
            continue
        history["poll"] = now
        verified = False
        try:
            normalize = lambda value: "".join(c.lower() for c in str(value) if c.isalnum())
            expected = normalize(target.get("mac", ""))
            if len(expected) != 12 or any(c not in "0123456789abcdef" for c in expected):
                raise ValueError("Invalid expected controller MAC")
            # Try the running transport's address before the static fallback
            # after a worker restart. Every candidate must still match the MAC.
            addresses = dict.fromkeys(filter(None, (
                history.get("ip"), history.get("configured_ip"),
                target.get("fallback_ip"), target["host"],
            )))
            info = None
            errors = []
            for address in addresses:
                try:
                    candidate = wled_info(address)
                    if normalize(candidate.get("mac", "")) != expected:
                        raise ValueError("Controller identity mismatch")
                    info = candidate
                    break
                except Exception as exc:
                    errors.append(f"{address}: {exc}")
            if info is None:
                raise RuntimeError("; ".join(errors) or "No controller address available")
            stamp = datetime.now().astimezone().isoformat()
            old_ip = history.get("ip") or history.get("configured_ip") or target.get("fallback_ip")
            was_offline = history.get("online") is False
            outage_started = history.pop("outage_started_monotonic", None)
            if was_offline:
                duration = max(0, now-outage_started) if outage_started is not None else 0
                history["last_outage_seconds"] = round(duration, 1)
                history["last_reconnected_at"] = stamp
                LOG.info("WLED connection restored for %s after %.1f seconds; uptime=%s, RSSI=%s, FPS=%s",
                         device_id, duration, info.get("uptime"), info.get("wifi", {}).get("rssi"),
                         info.get("leds", {}).get("fps"))
            previous_uptime = history.get("uptime_seconds")
            uptime = info.get("uptime")
            if previous_uptime is not None and uptime is not None and uptime < previous_uptime:
                history["observed_reboots"] = history.get("observed_reboots", 0)+1
                LOG.warning("Observed WLED reboot for %s", device_id)
            history.update(online=True, live=bool(info.get("live")), error=None, checked=stamp,
                           last_success_at=stamp, consecutive_failures=0, uptime_seconds=uptime,
                           free_heap_bytes=info.get("freeheap"), display_fps=info.get("leds", {}).get("fps"),
                           wifi_rssi=info.get("wifi", {}).get("rssi"),
                           wifi_bssid=info.get("wifi", {}).get("bssid"),
                           wifi_channel=info.get("wifi", {}).get("channel"))
            history.pop("warning", None)
            history.pop("warning_at", None)
            verified = True
            if info.get("ip"):
                history["ip"] = info["ip"]
            moved = bool(info.get("ip") and old_ip and info["ip"] != old_ip)
            if moved:
                history["address_refresh_pending"] = True
            if info.get("live") and not history.get("address_refresh_pending"):
                history.pop("recovery_error", None)
                continue
            if now - history["recover"] < 60:
                continue
            history["recover"] = now
            if info.get("ip"):
                device = api(settings, "/api/devices").get("devices", {}).get(device_id, {})
                config = dict(device.get("config", {}))
                address = config.get("ip_address", "")
                if config and address != info["ip"]:
                    config["ip_address"] = info["ip"]
                    api(settings, f"/api/devices/{quote(device_id, safe='')}", "PUT", {"config": config})
            api(settings, f"/api/devices/{quote(device_id, safe='')}", "POST")
            current = virtuals["virtuals"].get(virtual_id, {}).get("effect")
            path = f"/api/virtuals/{quote(virtual_id, safe='')}"
            active = virtuals["virtuals"].get(virtual_id, {}).get("active", False)
            needs_effect = not current or not active
            if not on:
                needs_effect |= (current or {}).get("type") != BLACK["type"] or (current or {}).get("config", {}).get("color") != "#000000"
            if needs_effect:
                effect = (current or settings["day_effects"][virtual_id]) if on else BLACK
                api(settings, path + "/effects", "POST", effect)
                api(settings, path, "PUT", {"active": True})
            history.pop("address_refresh_pending", None)
            history.pop("recovery_error", None)
            LOG.info("Recovered WLED live input for %s", device_id)
        except Exception as exc:
            if verified:
                # A local API recovery error is not a controller Wi-Fi outage.
                history["recovery_error"] = str(exc)
                LOG.warning("WLED reachable but recovery failed for %s: %s", device_id, exc)
                success = False
                continue
            if history.get("online") is not False:
                history["outage_count"] = history.get("outage_count", 0)+1
                history["outage_started_monotonic"] = now
                history["last_outage_started_at"] = datetime.now().astimezone().isoformat()
            history["consecutive_failures"] = history.get("consecutive_failures", 0)+1
            history.update(online=False, live=False, error=str(exc),
                           checked=datetime.now().astimezone().isoformat())
            warning = str(exc)
            if warning != history.get("warning") or now-history.get("warning_at", -1000) >= 300:
                LOG.warning("WLED health check failed for %s: %s", device_id, exc)
                history.update(warning=warning, warning_at=now)
            success = False
    return success


def setup_logging(filename="windows-startup.log"):
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(CONFIG_DIR / filename,
                                 maxBytes=512000, backupCount=2,
                                 encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    LOG.addHandler(handler)
    LOG.setLevel(logging.INFO)


def acquire_mutex(role="Controller"):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
    kernel.CreateMutexW.restype = ctypes.c_void_p
    user = getpass.getuser().casefold().encode("utf-8")
    user_key = hashlib.sha256(user).hexdigest()[:20]
    handle = kernel.CreateMutexW(None, False,
                                 "Global\\LedFxErdtreeStartup" + role + "-" + user_key)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    if ctypes.get_last_error() == 183:
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel.CloseHandle(handle)
        return None
    return handle


def write_status(name, **values):
    """Atomic heartbeat for the watchdog and a readable diagnostic receipt."""
    path = CONFIG_DIR / name
    temp = path.with_name(path.stem+f".{os.getpid()}.new")
    try:
        temp.write_text(json.dumps({"pid": os.getpid(), "updated": datetime.now().astimezone().isoformat(),
                                    **values}, indent=2), encoding="utf-8")
        for attempt in range(4):
            try:
                temp.replace(path)
                return True
            except PermissionError:
                if attempt == 3:
                    raise
                time.sleep(.025*(attempt+1))
    except OSError as exc:
        # Diagnostics must never take down an otherwise healthy LED controller.
        LOG.warning("Status receipt unavailable for %s; control continues: %s", name, exc)
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass
        return False


def probe_microphone(settings, name):
    result = subprocess.run([settings["python"], str(ROOT/"scripts/probe_audio_input.py"), "--name", name],
                            capture_output=True, text=True, stdin=subprocess.DEVNULL,
                            creationflags=subprocess.CREATE_NO_WINDOW, timeout=8)
    return result.returncode == 0 and json.loads(result.stdout).get("available", False)


def check_audio_recovery(settings, on, virtuals, state, now=None):
    """Refresh stale PortAudio catalogs only when a fresh intended-input probe works."""
    now = time.monotonic() if now is None else now
    if not on or now-state.get("probe", -1000) < 120 or now-state.get("restart", -1000) < 600:
        return False
    for vid in managed_virtuals(settings, True, virtuals):
        effect = virtuals["virtuals"].get(vid, {}).get("effect", {})
        if effect.get("type") != "chromance_effect_erdtree_astra":
            continue
        status = api(settings, f"/api/virtuals/{quote(vid, safe='')}/telemetry")
        if status.get("input_available", True) or status.get("input_open_failures", 0) < 12:
            continue
        state["probe"] = now
        config = api(settings, "/api/config").get("audio", {})
        name = config.get("audio_device_name", "")
        if name.startswith("WEB AUDIO:"):
            return False
        if probe_microphone(settings, name):
            LOG.info("Microphone available to a fresh process; refreshing audio without restarting the animation")
            result = api(settings, "/api/audio/devices/refresh", "POST")
            state["restart"] = now
            return bool(result.get("refreshed"))
    return False


def controller_workers():
    script = os.path.normcase(str(Path(__file__).resolve()))
    found = []
    for process in psutil.process_iter(["cmdline", "exe", "ppid"]):
        args = process.info["cmdline"] or []
        if (len(args) == 3 and args[-1] == "--run"
                and os.path.normcase(args[1]) == script
                and Path(process.info["exe"] or "").name.lower() in ("python.exe", "pythonw.exe")):
            found.append(process)
    parents = {p.info["ppid"] for p in found}
    return [p for p in found if p.pid not in parents]


def ledfx_processes(settings):
    """Find only this project's exact Python -m ledfx/config/port processes."""
    found = []
    for process in psutil.process_iter(["cmdline", "exe"]):
        args = process.info["cmdline"] or []
        try:
            if (Path(process.info["exe"] or "").name.lower() in ("python.exe", "pythonw.exe")
                    and args[args.index("-m")+1] == "ledfx"
                    and os.path.normcase(args[args.index("--config")+1]) == os.path.normcase(str(CONFIG_DIR))
                    and args[args.index("--port")+1] == str(settings["port"])):
                found.append(process)
        except (ValueError, IndexError):
            pass
    return found


def wait_for_ledfx_exit(processes, timeout=20):
    _, alive = psutil.wait_procs(processes, timeout=timeout)
    if alive:
        raise RuntimeError("LedFx is still finishing shutdown; configuration was not rewritten")


def heartbeat_stale(path, worker_pid, now=None, grace=90):
    """Missing/old receipts are stale; a different worker's receipt is ignored."""
    now = time.time() if now is None else now
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data.get("pid") != worker_pid or now - path.stat().st_mtime > grace
    except (OSError, ValueError):
        return True


def maintenance_active(now=None):
    now = time.time() if now is None else now
    try:
        receipt = json.loads((CONFIG_DIR / "windows-maintenance.json").read_text(encoding="utf-8"))
        return now < receipt["expires"] <= now + 120
    except (OSError, ValueError, KeyError, TypeError):
        return False


def launch_watchdog():
    """Use WMI to launch independently of the invoking terminal/app process job."""
    settings = json.loads(SETTINGS.read_text(encoding="utf-8"))
    command = subprocess.list2cmdline([
        str(Path(settings["python"]).with_name("pythonw.exe")),
        str(Path(__file__).resolve()), "--watch"])
    literal = lambda value: "'" + str(value).replace("'", "''") + "'"
    script = (
        "$ErrorActionPreference='Stop';"
        "$launchOptions=New-CimInstance -ClassName Win32_ProcessStartup -Namespace root/cimv2 "
        "-ClientOnly -Property @{ShowWindow=[uint16]0};"
        "$receipt=Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{"
        "CommandLine=" + literal(command) + ";CurrentDirectory=" + literal(ROOT) + ";"
        "ProcessStartupInformation=$launchOptions};"
        "if($receipt.ReturnValue -ne 0){throw ('Hidden launch failed: '+$receipt.ReturnValue)};"
        "$receipt | Select-Object ProcessId,ReturnValue | ConvertTo-Json -Compress"
    )
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    result = subprocess.run([str(shell), "-NoProfile", "-NonInteractive", "-Command", script],
                            capture_output=True, text=True, stdin=subprocess.DEVNULL,
                            creationflags=subprocess.CREATE_NO_WINDOW, timeout=20, check=True)
    return json.loads(result.stdout)["ProcessId"]


def watch():
    setup_logging("windows-watchdog.log")
    mutex = acquire_mutex("Watchdog")
    if mutex is None:
        LOG.info("Watchdog already running; duplicate ignored")
        return
    last_launch = -1000.0
    stale_since = None
    LOG.info("Watchdog started; hidden startup and controller recovery enabled")
    while True:
        try:
            if maintenance_active():
                write_status("windows-watchdog-status.json", state="maintenance")
                time.sleep(5)
                continue
            workers = controller_workers()
            now = time.monotonic()
            if workers:
                stale = heartbeat_stale(CONFIG_DIR / "windows-controller-status.json", workers[0].pid)
                stale_since = (now if stale_since is None else stale_since) if stale else None
                # Give a resumed PC/old controller time to write its heartbeat.
                if stale_since is not None and now - stale_since >= 45:
                    LOG.warning("Controller heartbeat stalled; restarting PID %s", workers[0].pid)
                    for worker in workers:
                        worker.terminate()
                        worker.wait(10)
                    workers = []
                    stale_since = None
            if not workers and now - last_launch >= 10:
                settings = json.loads(SETTINGS.read_text(encoding="utf-8"))
                output_path = CONFIG_DIR / "startup-controller-console.log"
                if output_path.exists() and output_path.stat().st_size > 512000:
                    output_path.replace(output_path.with_suffix(".previous.log"))
                with output_path.open("a", encoding="utf-8") as output:
                    process = subprocess.Popen(
                        [str(Path(settings["python"]).with_name("pythonw.exe")),
                         str(Path(__file__).resolve()), "--run"], cwd=ROOT,
                        stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                        creationflags=subprocess.CREATE_NO_WINDOW)
                last_launch = now
                LOG.info("Started controller launcher PID %s", process.pid)
            write_status("windows-watchdog-status.json", state="watching",
                         controller_pids=[p.pid for p in workers])
        except Exception:
            LOG.exception("Watchdog iteration failed; retrying")
        time.sleep(5)


def run():
    setup_logging()
    mutex = acquire_mutex()
    if mutex is None:
        LOG.info("Controller already running; duplicate startup ignored")
        return
    settings = json.loads(SETTINGS.read_text(encoding="utf-8"))
    child = None
    applied = None
    last_launch = -1000.0
    last_error = None
    previous_virtuals = set()
    health_state = {}
    addresses_loaded = not settings.get("health_targets")
    audio_recovery_state = {}
    pending_apply = False
    last_api_success = None
    unavailable_since = None
    LOG.info("Controller started: %s-%s local time", settings["on"], settings["off"])
    while True:
        reachable = False
        hardware_healthy = None
        brightness = {}
        try:
            virtuals = api(settings, "/api/virtuals")
            reachable = True
            last_api_success = datetime.now().astimezone().isoformat()
            unavailable_since = None
            desired = lights_on(datetime.now(), settings["on"], settings["off"])
            ids = set(virtuals["virtuals"])
            if applied is None and can_adopt_output(settings, desired, virtuals):
                applied, previous_virtuals = desired, ids
                LOG.info("Adopted existing %s output; animation phase preserved", "daytime" if desired else "night")
            if (desired != applied or ids != previous_virtuals or pending_apply or
                    hours_need_apply(settings, desired, virtuals)):
                pending_apply = not apply_hours(settings, desired, virtuals,
                                                transition=desired != applied)
                # Record the transition even on partial failure: retry only the
                # remaining bad virtuals, preserving healthy animation phase.
                applied = desired
                previous_virtuals = ids
                if settings.get("health_targets"):
                    virtuals = api(settings, "/api/virtuals")
            try:
                brightness = apply_time_brightness(settings, desired, virtuals)
            except (KeyError, ValueError, TypeError) as exc:
                LOG.warning("Time-of-day brightness deferred: %s", exc)
            if not addresses_loaded:
                try:
                    devices = api(settings, "/api/devices")["devices"]
                    for device_id in settings["health_targets"]:
                        address = devices.get(device_id, {}).get("config", {}).get("ip_address")
                        if address:
                            health_state.setdefault(device_id, {"poll": -1000.0, "recover": -1000.0})[
                                "configured_ip"
                            ] = address
                    addresses_loaded = True
                except Exception as exc:
                    LOG.debug("Cannot read configured WLED addresses yet: %s", exc)
            hardware_healthy = check_health(settings, desired, virtuals, health_state)
            try:
                check_audio_recovery(settings, desired, virtuals, audio_recovery_state)
            except Exception as exc:
                LOG.debug("Audio recovery check deferred: %s", exc)
            last_error = None
        except Exception as exc:
            error = str(exc)
            if error != last_error:
                LOG.warning("%s", error)
                last_error = error
            if not reachable:
                unavailable_since = time.monotonic() if unavailable_since is None else unavailable_since
                if child is not None and child.poll() is None and time.monotonic() - unavailable_since >= 60:
                    LOG.error("Owned LedFx API unresponsive for 60 seconds; restarting PID %s", child.pid)
                    # Kill only this Popen's descendants/launcher, never by process name.
                    owner = psutil.Process(child.pid)
                    descendants = owner.children(recursive=True)
                    for process in reversed(descendants):
                        process.terminate()
                    owner.terminate()
                    child.wait(10)
                    last_launch = -1000.0
                    unavailable_since = None
            # Only launch when our child has exited and the API is unavailable.
            if not reachable and (child is None or child.poll() is not None) and time.monotonic() - last_launch >= 30:
                # API closes before the process finishes saving config.json.
                # Do not launch a second reader against an in-progress save.
                finishing = ledfx_processes(settings)
                if finishing:
                    if unavailable_since is not None and time.monotonic()-unavailable_since >= 60:
                        LOG.error("Existing same-config LedFx unresponsive for 60 seconds; restarting")
                        for process in finishing:
                            try:
                                process.terminate()
                            except psutil.NoSuchProcess:
                                pass
                        wait_for_ledfx_exit(finishing, timeout=10)
                    else:
                        write_status("windows-controller-status.json", state="awaiting_shutdown",
                                     api_reachable=False, last_api_success=last_api_success)
                        time.sleep(1)
                        continue
                last_launch = time.monotonic()
                with (CONFIG_DIR / "windows-ledfx-console.log").open("w", encoding="utf-8") as output:
                    launch_env = os.environ.copy()
                    launch_env["PYTHONFAULTHANDLER"] = "1"
                    child = subprocess.Popen(
                        [settings["python"], "-u", "-m", "ledfx", "--no-tray",
                         "--offline", "--clear-effects", "--port", str(settings["port"]),
                         "--config", str(CONFIG_DIR)],
                        cwd=ROOT, stdin=subprocess.DEVNULL, stdout=output,
                        stderr=subprocess.STDOUT,
                        creationflags=subprocess.CREATE_NO_WINDOW,
                        env=launch_env,
                    )
                LOG.info("Launched LedFx PID %s", child.pid)
                applied = None
                previous_virtuals = set()
        write_status("windows-controller-status.json", state="running" if reachable else "recovering",
                     api_reachable=reachable, last_api_success=last_api_success,
                     schedule_on=applied, last_error=last_error,
                     brightness=brightness,
                     hardware_healthy=hardware_healthy,
                     hardware=health_state,
                     ledfx_launcher_pid=child.pid if child is not None else None)
        time.sleep(1 if applied is None else 5)


def install():
    import shutil
    import winreg
    import sounddevice as sd
    from ledfx.effects.audio import AudioInputSource

    setup_logging()
    config_path = CONFIG_DIR / "config.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    backup = CONFIG_DIR / ("config-before-startup-" + datetime.now().strftime("%Y%m%d-%H%M%S") + ".json")
    shutil.copy2(config_path, backup)
    if SETTINGS.exists():
        settings = json.loads(SETTINGS.read_text(encoding="utf-8"))
    else:
        day_effects = {}
        for virtual in config.get("virtuals", []):
            effect = virtual.get("effect")
            if effect:
                day_effects[virtual["id"]] = effect
        if not any(e.get("type") == "chromance_effect_erdtree" for e in day_effects.values()):
            raise RuntimeError("No configured Erdtree virtual; select the 560-pixel tree first")
        settings = {"on": "08:30", "off": "21:30", "port": config.get("port", 1234),
                    "python": str(Path(sys.executable)), "day_effects": day_effects}
        SETTINGS.write_text(json.dumps(settings, indent=2), encoding="utf-8")

    # The user requested the current default INPUT microphone, including RDP.
    devices = AudioInputSource.input_devices()
    mic_index = int(sd.default.device[0])
    if mic_index not in devices:
        raise RuntimeError("Windows does not expose a default microphone")
    audio = config.setdefault("audio", {})
    audio["audio_device"] = mic_index
    audio["audio_device_name"] = devices[mic_index]
    audio.pop("device_index", None)
    audio["min_volume"] = 0.2
    # Let the controller activate the appropriate effect after startup.
    for virtual in config.get("virtuals", []):
        virtual["active"] = False
    config_path.write_text(json.dumps(config, indent=4), encoding="utf-8")
    pythonw = Path(settings["python"]).with_name("pythonw.exe")
    command = subprocess.list2cmdline([str(pythonw), str(Path(__file__).resolve()), "--watch"])
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
        winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, command)
    print(json.dumps({"startup_command": command, "settings": str(SETTINGS),
                      "backup": str(backup), "microphone": devices[mic_index]}, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--install", action="store_true")
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--watch", action="store_true")
    args = parser.parse_args()
    if os.name != "nt":
        parser.error("Windows only")
    if args.install:
        install()
    elif args.run:
        try:
            run()
        except Exception:
            LOG.exception("Startup controller crashed")
            raise
    elif args.watch:
        watch()
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
