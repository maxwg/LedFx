"""Check the brightness curve, night priority and isolated in-place updates."""
from copy import deepcopy
from datetime import datetime
from unittest.mock import patch

from scripts import windows_startup as startup


SCHEDULE = {
    "enabled": True,
    "virtual_ids": ["tree"],
    "points": [
        {"time": "08:30", "brightness": .85},
        {"time": "10:00", "brightness": 1.0},
        {"time": "15:00", "brightness": 1.0},
        {"time": "18:00", "brightness": .80},
        {"time": "20:00", "brightness": .65},
        {"time": "21:30", "brightness": .55},
    ],
}


def at(hour, minute=0, second=0):
    return datetime(2026, 10, 17, hour, minute, second)


def main():
    curve = lambda now: startup.time_of_day_brightness(now, SCHEDULE)
    for hour, minute, expected in [(8,30,.85), (10,0,1), (12,30,1),
                                  (15,0,1), (18,0,.8), (20,0,.65), (21,30,.55)]:
        assert abs(curve(at(hour, minute)) - expected) < 1e-9
    assert abs(curve(at(9,15))-.925) < 1e-9
    assert abs(curve(at(16,30))-.9) < 1e-9
    day = [curve(at(minute//60, minute%60)) for minute in range(8*60+30, 21*60+31)]
    assert all(.55 <= value <= 1 for value in day)
    assert all(a <= b for a,b in zip(day[:91], day[1:91]))
    assert all(a >= b for a,b in zip(day[390:], day[391:]))
    for hour in (10,15):
        assert abs(curve(at(hour-1,59,59))-curve(at(hour))) < 1e-6
        assert abs(curve(at(hour,0,1))-curve(at(hour))) < 1e-6
    # The same local wall time has the same level across DST clock folds.
    assert curve(at(9).replace(fold=0)) == curve(at(9).replace(fold=1))

    settings = {"day_effects": {"tree": {"type":"astra"}},
                "disabled_virtuals": ["alias"], "brightness_schedule": SCHEDULE}
    virtuals = {"virtuals": {
        "tree": {"active": True, "config": {"max_brightness": 1}, "effect": {"type":"astra"}},
        "alias": {"active": True, "effect": {"type":"astra"}},
        "other": {"active": True, "effect": {"type":"astra"}},
    }}
    with patch.object(startup, "api", return_value={}) as api:
        report = startup.apply_time_brightness(settings, True, virtuals, at(18))
        api.assert_called_once_with(settings, "/api/virtuals", "POST",
                                    {"id":"tree", "config":{"max_brightness":.8}})
        assert report["tree"]["applied"] and report["tree"]["updated"]
        api.reset_mock()
        virtuals["virtuals"]["tree"]["config"]["max_brightness"] = .8
        startup.apply_time_brightness(settings, True, virtuals, at(18,0,5))
        api.assert_not_called()  # Invisible changes do not rewrite config.
        for now in (at(8,29), at(21,30), at(23)):
            assert not startup.apply_time_brightness(settings, startup.lights_on(now), virtuals, now)
        api.assert_not_called()
        night = deepcopy(virtuals)
        night["virtuals"]["tree"]["effect"] = startup.BLACK
        assert not startup.apply_time_brightness(settings, True, night, at(10))
        api.assert_not_called()
        disabled = deepcopy(settings)
        disabled["brightness_schedule"]["enabled"] = False
        assert not startup.apply_time_brightness(disabled, True, virtuals, at(10))
        api.assert_not_called()
        api.side_effect = RuntimeError("API busy")
        assert not startup.apply_time_brightness(settings, True, virtuals, at(10))["tree"]["applied"]
    for points in ([], [{"time":"10:00","brightness":1.1}],
                   [{"time":"10:00","brightness":1}, {"time":"09:00","brightness":.8}]):
        try:
            startup.time_of_day_brightness(at(10), {"points":points})
        except ValueError:
            pass
        else:
            raise AssertionError("Invalid curve accepted")
    print("PASS: brightness anchors, smooth plateau/ramps, local clock, night priority, scoped in-place output updates, bounded writes and failed-update retry")


if __name__ == "__main__":
    main()
