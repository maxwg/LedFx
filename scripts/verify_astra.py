"""Deterministic sound response, timing, rendering benchmark and geometry preview."""
import json
import logging.handlers
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageDraw, ImageFilter
import ledfx.effects.chromance_effect_erdtree_astra as module
from ledfx.effects.chromance_effect_erdtree import ChromanceRippleEffect

CLOCK = SimpleNamespace(now=1000.0)


class Audio:
    def __init__(self, rms=0, bands=(0, 0, 0)):
        self.rms, self.bands = rms, bands

    def volume(self, filtered=False):
        return max(0, 1+20*np.log10(self.rms)/100) if self.rms else 0

    def beat_power(self, filtered=False):
        return self.bands[0]

    def lows_power(self, filtered=False):
        return self.bands[0]

    def mids_power(self, filtered=False):
        return self.bands[1]

    def high_power(self, filtered=False):
        return self.bands[2]


def create():
    result = module.ChromanceErdtreeAstra(SimpleNamespace(), {})
    result.on_activate(560)
    return result


def step(effect, age, audio=None):
    CLOCK.now = 1000+age
    if audio is not None:
        effect.audio_data_updated(audio)
    effect.render()
    assert effect.pixels.shape == (560, 3)
    assert np.isfinite(effect.pixels).all()
    assert 0 <= effect.pixels.min() <= effect.pixels.max() <= 255
    return effect.pixels.copy()


def verify():
    coordinates, branch = module.tree_geometry()
    assert len(np.unique(coordinates, axis=0)) == 560
    assert branch.sum() == 280
    CLOCK.now = 1000
    quiet, loud = create(), create()
    for frame in range(60):
        step(quiet, frame/30, Audio())
        step(loud, frame/30, Audio())
    silent = step(quiet, 2.1, Audio())
    for frame in range(4):
        response = step(loud, 2+frame/30, Audio(.03, (.8, .4, .2)))
    ratio = float(response[:, 0].mean()/silent[:, 0].mean())
    assert ratio > 1.8, ratio
    assert loud._pulses[-1][1] > .5
    for frame in range(91):
        step(loud, 2.1+frame/30)  # Missing callbacks also return to ambient.
    assert loud._envelope.max() < .0001
    assert loud.pixels[:, 0].mean() > 5
    for frame in range(300):
        step(loud, 5.2+frame/30, Audio(.06 if frame % 10 < 4 else 0, (1,1,1)))
    assert len(loud._pulses) <= 8
    class Invalid(Audio):
        def volume(self, filtered=False):
            return float("nan")
    step(loud, 15.3, Invalid())
    try:
        loud.on_activate(100)
        raise AssertionError("Non-Chromance layout accepted")
    except ValueError:
        pass
    CLOCK.now = 1000
    frames = []
    for fps in (21, 60):
        CLOCK.now = 1000
        effect = create()
        for i in range(1, fps*4+1):
            step(effect, i/fps, Audio(.008, (.25, .3, .4)))
        frames.append(effect.pixels.copy())
    difference = float(np.abs(frames[0]-frames[1]).mean())
    assert difference < 2, difference

    CLOCK.now = 1000
    effect = create()
    elapsed = []
    for i in range(2000):
        CLOCK.now += 1/30
        effect.audio_data_updated(Audio(.015, (.6, .3, .4)))
        start = time.perf_counter_ns()
        effect.render()
        elapsed.append((time.perf_counter_ns()-start)/1000)
    legacy = ChromanceRippleEffect(SimpleNamespace(), {"heat_amount": 1})
    legacy.on_activate(560)
    legacy.volumeHistory[0] = 25
    old_elapsed = []
    for _ in range(2000):
        start = time.perf_counter_ns()
        legacy.render()
        old_elapsed.append((time.perf_counter_ns()-start)/1000)
    results = {"100ms_red_brightness_ratio": round(ratio, 2),
               "21_vs_60fps_mean_channel_difference": round(difference, 3),
               "astra_render_us_median": round(float(np.median(elapsed)), 2),
               "astra_render_us_p95": round(float(np.percentile(elapsed, 95)), 2),
               "previous_render_us_median_at_volume25": round(float(np.median(old_elapsed)), 2)}
    print(json.dumps(results, indent=2))
    return results


def preview(wander=0.0, speech=False):
    coordinates, _ = module.tree_geometry()
    xy = np.c_[(coordinates[:,0]+2.9)*64, (4.3-coordinates[:,1])*96+65]
    CLOCK.now = 1000
    quiet, music = create(), create()
    music._config["wander_amount"] = wander
    if speech:
        music._config.update(calm_speech=True, sensitivity=.7, audio_impact=.45,
                             heat_amount=.25, shimmer=.4, flow_speed=.85, color_variety=.55)
    music._rng = np.random.default_rng(71329)
    frames = []
    for i in range(120):
        age = i/20
        # Synthetic two-Hz beat with sustained quieter music between hits.
        beat = np.exp(-((age % .5)/.095)**2)
        rms = .0025+.03*beat
        a = step(quiet, age, Audio())
        b = step(music, age, Audio(rms, (.15+.85*beat,.25,.4)))
        canvas = Image.new("RGB", (800, 560), (7, 9, 11))
        dots = Image.new("RGB", canvas.size)
        d = ImageDraw.Draw(dots)
        for offset, pixels in [(12,a),(412,b)]:
            colors = np.clip(pixels,0,255).astype(np.uint8)
            for (x,y), color in zip(xy, colors):
                d.ellipse((x+offset-2,y-2,x+offset+2,y+2), fill=tuple(color))
        glow = dots.filter(ImageFilter.GaussianBlur(5))
        canvas = Image.fromarray(np.clip(np.asarray(canvas,dtype=int)+np.asarray(glow,dtype=int)*2+np.asarray(dots,dtype=int),0,255).astype("uint8"))
        d=ImageDraw.Draw(canvas)
        d.text((25,20),"CHROMANCE - ERDTREE - ASTRA",fill=(240,207,133))
        d.text((25,45),"Golden ambient / no microphone",fill=(190,180,160))
        d.text((425,45),"Gentle colors + synthetic sound" if speech else "Wandering colors + synthetic sound" if wander else "Synthetic sound / bass + leaves + red heat",fill=(190,180,160))
        d.text((25,530),"Geometry preview; physical LED color and brightness depend on the diffuser and power limit.",fill=(150,145,135))
        frames.append(canvas)
    output = Path(__file__).resolve().parents[1]/"docs"/"_static"
    output.mkdir(exist_ok=True)
    name = "erdtree-astra-gentle-colors" if speech else "erdtree-astra-wandering" if wander else "erdtree-astra-preview"
    frames[70 if wander else 18].save(output/(name+".png"))
    frames[0].save(output/(name+".gif"),save_all=True,append_images=frames[1:],duration=50,loop=0,optimize=True)
    print("Preview:",output/(name+".gif"))


if __name__ == "__main__":
    with patch.object(module, "monotonic", lambda: CLOCK.now):
        result = verify()
        preview()
    output=Path(__file__).resolve().parents[1]/"docs"/"_static"/"erdtree-astra-verification.json"
    output.write_text(json.dumps(result,indent=2),encoding="utf-8")
