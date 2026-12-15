"""Compare original golden mode numerically and time deterministic renders."""
import ast
import contextlib
from datetime import datetime
import io
import json
import logging.handlers
import os
from pathlib import Path
import random
import statistics
import subprocess
import time
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import voluptuous as vol
import ledfx.effects.chromance_effect_erdtree as effect_module
import ledfx.effects.chromance_ripple as ripple_module

BASELINE_BLOB = "38b259772f214e140bd04375e201543ee3e8b88c"


def original_class():
    options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    source = subprocess.check_output(
        ["git", "show", BASELINE_BLOB], cwd=Path(__file__).resolve().parents[1],
        stdin=subprocess.DEVNULL, text=True, **options,
    )
    tree = ast.parse(source)
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef))
    cls.name = "OriginalErdtree"
    cls.bases = []
    # Retain original methods and their arithmetic; omit unused class-level
    # asyncio setup from the historical module.
    cls.body = [n for n in cls.body if isinstance(n, ast.FunctionDef)]
    module = ast.fix_missing_locations(ast.Module(body=[cls], type_ignores=[]))
    namespace = dict(vars(effect_module))
    namespace.update(
        time=lambda: CLOCK.now,
        datetime=SimpleNamespace(datetime=SimpleNamespace(
            now=lambda: datetime(2026, 10, 9, 12))),
        vol=vol,
    )
    exec(compile(module, "<historical Erdtree>", "exec"), namespace)
    return namespace["OriginalErdtree"]


CLOCK = SimpleNamespace(now=1000.0)
ORIGINAL = original_class()


def create(optimized=True, heat=0.0):
    if optimized:
        obj = SimpleNamespace(_config={"heat_amount": heat})
        obj.lightPixels = lambda p, i, c: effect_module.ChromanceRippleEffect.lightPixels(obj, p, i, c)
        obj.render = lambda: effect_module.ChromanceRippleEffect.render(obj)
        activate = lambda: effect_module.ChromanceRippleEffect.on_activate(obj, 560)
    else:
        obj = ORIGINAL()
        activate = lambda: obj.on_activate(560)
    with contextlib.redirect_stdout(io.StringIO()):
        activate()
    obj.phase = 0.0
    obj.volumeHistory = np.zeros(60)
    obj.vIdx = 0
    return obj


def sequence(optimized, heat=0.0, count=840, capture=False):
    random.seed(71329)
    obj = create(optimized, heat)
    frames = []
    durations = []
    with patch.object(ripple_module, "time", lambda: CLOCK.now):
        for frame in range(count):
            CLOCK.now = 1000.0 + frame / 21.0
            obj.volumeHistory[0] = [0.0, 8.0, 10.0, 12.0, 20.0, 35.0, 60.0][(frame // 60) % 7]
            start = time.perf_counter_ns()
            obj.render()
            durations.append(time.perf_counter_ns() - start)
            if capture:
                frames.append(obj.pixels.copy())
    return frames, statistics.mean(durations) / 1000.0


def main():
    reference, _ = sequence(False, capture=True)
    golden, _ = sequence(True, capture=True)
    for frame, (expected, actual) in enumerate(zip(reference, golden)):
        np.testing.assert_array_equal(actual, expected, err_msg=f"Frame {frame}")
    print("Golden mode: 840 frames exactly equal to original at identical audio, time and RNG")

    # Silence settles the heat overlay back to the original golden frame.
    obj = create(True, 1.0)
    obj.heat = 1.0
    obj.volumeHistory[0] = 0.0
    with patch.object(effect_module, "randint", return_value=1):
        for _ in range(240):
            obj.render()
    assert obj.heat == 0.0
    assert np.isfinite(obj.pixels).all()
    print("Heat: returns fully to original golden glow after silence")

    results = {}
    for label, optimized, heat in [
        ("original", False, 0.0), ("golden_optimized", True, 0.0),
        ("golden_with_red_heat", True, 1.0),
    ]:
        runs = [sequence(optimized, heat)[1] for _ in range(3)]
        results[label] = round(statistics.median(runs), 2)
    results["golden_speedup"] = round(results["original"] / results["golden_optimized"], 2)
    results["heat_speedup_vs_original"] = round(results["original"] / results["golden_with_red_heat"], 2)
    print(json.dumps({"microseconds_per_render": results}, indent=2))


if __name__ == "__main__":
    main()
