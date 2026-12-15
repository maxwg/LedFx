"""Simulated startup/schedule/recovery checks; no network or process changes."""
from copy import deepcopy
from datetime import datetime
from unittest.mock import patch

from scripts import windows_startup as startup


def run():
    settings = {"port": 1234, "on": "08:30", "off": "21:30",
                "day_effects": {"alias": {"type": "mic_animation"},
                                "tree": {"type": "chromance_effect_erdtree"}},
                "disabled_virtuals": ["disabled"],
                "health_targets": {"wled": {"host": "192.0.2.1", "mac": "AA:BB:CC:DD:EE:FF",
                                            "virtual_id": "tree"}}}
    virtuals = {"paused": True, "virtuals": {
        "alias": {"active": False, "effect": {}},
        "tree": {"active": False, "effect": {}},
        "other": {"active": True, "effect": {"type": "user_effect"}},
        "disabled": {"active": True, "effect": {"type": "bad_alias"}},
        "dormant": {"active": False, "effect": {"type": "unmanaged"}},
    }}
    calls = []

    def api(settings, path, method="GET", body=None):
        calls.append((path, method, body))
        if path.startswith("/api/virtuals/alias"):
            raise RuntimeError("vanished microphone")
        return {"status": "success"}

    # At 09:00 an offline microphone alias cannot block the real tree.
    assert startup.lights_on(datetime(2026, 10, 12, 9), "08:30", "21:30")
    with patch.object(startup, "api", side_effect=api):
        assert startup.hours_need_apply(settings, True, virtuals)
        assert not startup.apply_hours(settings, True, virtuals)
        assert ("/api/virtuals/tree/effects", "POST", settings["day_effects"]["tree"]) in calls
        assert ("/api/virtuals/tree", "PUT", {"active": True}) in calls
        assert ("/api/virtuals/disabled", "PUT", {"active": False}) in calls
        assert ("/api/virtuals", "PUT", None) in calls
        assert not any(path.startswith("/api/virtuals/other") for path, _, _ in calls)

        # Partial retry preserves the already healthy user-selected tree.
        calls.clear()
        live = deepcopy(virtuals)
        live["paused"] = False
        live["virtuals"]["disabled"]["active"] = False
        live["virtuals"]["tree"] = {"active": True, "effect": {"type": "user_selected"}}
        assert not startup.apply_hours(settings, True, live, transition=False)
        assert not any(path.startswith("/api/virtuals/tree") for path, _, _ in calls)

        # Night blacks active and managed IDs; disabled/dormant IDs stay off.
        calls.clear()
        assert not startup.apply_hours(settings, False, live)
        assert ("/api/virtuals/other/effects", "POST", startup.BLACK) in calls
        assert not any(path.startswith("/api/virtuals/disabled") or
                       path.startswith("/api/virtuals/dormant") for path, _, _ in calls)

        calls.clear()
        healthy = deepcopy(live)
        healthy["virtuals"]["alias"] = {"active": True, "effect": {"type": "user_selected"}}
        assert not startup.hours_need_apply(settings, True, healthy)
        assert startup.apply_hours(settings, True, healthy, transition=False)
        assert not calls

        # MAC mismatch prevents mutation; healthy live WLED is never reset.
        info = {"mac": "112233445566", "live": False}
        poll_calls = []

        def wled_info(host):
            poll_calls.append(host)
            return info

        with patch.object(startup, "wled_info", side_effect=wled_info):
            state = {}
            assert not startup.check_health(settings, True, healthy, state, now=0)
            assert not calls
            startup.check_health(settings, True, healthy, state, now=20)
            assert len(poll_calls) == 2  # Unavailable devices retry after ten seconds.
            info.update(mac="aabbccddeeff", live=True)
            assert startup.check_health(settings, True, healthy, state, now=30)
            assert not calls
            info["live"] = False
            assert startup.check_health(settings, True, healthy, state, now=60)
            assert calls[0][:2] == ("/api/devices/wled", "POST")
            assert len(calls) == 1  # Healthy virtual/effect survive transport recovery.
            calls.clear()
            startup.check_health(settings, True, healthy, state, now=90)
            assert not calls
            startup.check_health(settings, True, healthy, state, now=120)
            assert len(calls) == 1
            calls.clear()
            startup.check_health(settings, False, healthy, state, now=180)
            assert calls[1][2] == startup.BLACK

    for hour, minute, expected in [(8, 29, False), (8, 30, True), (21, 29, True), (21, 30, False)]:
        assert startup.lights_on(datetime(2026, 10, 12, hour, minute)) is expected
    assert startup.lights_on(datetime(2026, 10, 12, 23), "21:30", "08:30")
    assert not startup.lights_on(datetime(2026, 10, 12, 12), "21:30", "08:30")
    print("PASS: isolated morning failures, disabled aliases, preserved daytime effects, "
          "night scope, schedule boundaries, WLED identity/live/poll/recovery bounds")


if __name__ == "__main__":
    run()
