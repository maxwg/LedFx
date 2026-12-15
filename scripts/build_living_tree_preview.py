"""Record old/new real PCM renderers for a synchronized local preview and tests."""
import importlib.util
import json
import logging.handlers
from pathlib import Path
import time
from types import SimpleNamespace
from unittest.mock import patch
import wave

import numpy as np
from PIL import Image, ImageDraw, ImageFilter
import ledfx.effects.audio as audio
import ledfx.effects.chromance_effect_erdtree_astra as current
from ledfx.effects.erdtree_profiles import LIVING_TREE_CONFIG
from scripts.test_astra_pcm import samples, RATE, BLOCK
from scripts.verify_audio_recovery import Timer, core

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs/_static/living-tree"
BACKUP = Path.home()/"AppData/Roaming/.ledfx/backups/20261017-104540-pre-astra"
CHAPTERS = [("Silence: living branches", "silence", 8),
            ("Quiet 120 BPM groove", "quiet_beat", 8),
            ("Full 120 BPM groove", "music", 8),
            ("Bass: ember red", "bass_notes", 4),
            ("Mids: warm white", "mid_notes", 4), ("Treble: icy blue", "high_notes", 4),
            ("Eight notes per second", "dense_notes", 6),
            ("Return to silence", "silence_after", 8)]


def draw_frame(pixels, coordinates, size=(520, 420)):
    canvas = Image.new("RGB", size, (8, 11, 13))
    light = Image.new("RGB", size)
    draw = ImageDraw.Draw(light)
    scale = min((size[0]-65)/5.5, (size[1]-55)/4.2)
    for (x, y), rgb in zip(coordinates, pixels):
        xx, yy = size[0]/2+x*scale, size[1]-25-y*scale
        color = tuple(np.clip(rgb, 0, 255).astype(np.uint8))
        draw.ellipse((xx-2, yy-2, xx+2, yy+2), fill=color)
    glow = light.filter(ImageFilter.GaussianBlur(4))
    values = np.asarray(canvas, dtype=int)+np.asarray(glow, dtype=int)*2+np.asarray(light, dtype=int)
    return Image.fromarray(np.clip(values, 0, 255).astype(np.uint8))


def build():
    OUT.mkdir(parents=True, exist_ok=True)
    source = BACKUP/"source/ledfx/effects/chromance_effect_erdtree_astra.py"
    spec = importlib.util.spec_from_file_location("ledfx.effects.astra_previous_preview", source)
    before = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(before)
    previous_config = json.loads((BACKUP/"config/windows-startup.json").read_text())["day_effects"]["wled-d9d5ab"]["config"]
    clock = SimpleNamespace(now=1000.)
    before.monotonic = lambda: clock.now
    frames = [[], []]
    telemetry, chapters, waveform, render_times = [], [], [], [[], []]
    events = [[], []]
    last_event = [-1e9, -1e9]
    frame_no = 0
    with patch.object(audio.AudioInputSource, "activate", lambda self: None), \
         patch.object(audio.threading, "Timer", Timer), \
         patch.object(current, "monotonic", lambda: clock.now):
        effects, sources = [], []
        for cls, config in [(before.ChromanceErdtreeAstra, previous_config),
                            (current.ChromanceErdtreeAstra, LIVING_TREE_CONFIG)]:
            led = core()
            source = audio.AudioAnalysisSource(led, {})
            effect = cls(led, config)
            effect.on_activate(560)
            effect._rng = np.random.default_rng(731)
            source.subscribe(lambda e=effect, s=source: e.audio_data_updated(s))
            effects.append(effect)
            sources.append(source)
        for label, case, seconds in CHAPTERS:
            start = frame_no/60
            chapters.append(dict(label=label, case=case, start=start, end=start+seconds))
            for local_frame in range(seconds*60):
                t = (np.arange(BLOCK)+local_frame*BLOCK)/RATE
                pcm = (samples(case, t)*32767).astype("<i2")
                waveform.append(pcm)
                clock.now = 1000+frame_no/60
                for source in sources:
                    source._audio_sample_callback((pcm.astype(np.float32)/32767)[:, None], BLOCK, None, None)
                if frame_no % 3 == 0:
                    row = [round(frame_no/60, 3)]
                    for i, effect in enumerate(effects):
                        begin = time.perf_counter_ns()
                        effect.render()
                        render_times[i].append((time.perf_counter_ns()-begin)/1e6)
                        image = np.clip(effect.pixels, 0, 255).astype(np.uint8)
                        frames[i].append(image)
                        if effect._last_pulse != last_event[i] and effect._last_pulse > -1e8:
                            events[i].append(round(frame_no/60, 3))
                            last_event[i] = effect._last_pulse
                        row.extend([round(float(effect._envelope[0]), 4),
                                    round(float(effect._envelope[1]), 4),
                                    round(float(image.mean()), 3), len(getattr(effect,"_notes",effect._pulses)),
                                    len(effect._wanderers)])
                    telemetry.append(row)
                frame_no += 1
    coordinates, _ = current.tree_geometry()
    rows = np.asarray(telemetry)
    results = {}
    for chapter in chapters:
        selected = (rows[:, 0] >= chapter["start"]) & (rows[:, 0] < chapter["end"])
        report = {}
        for i, name in enumerate(("before", "living")):
            data = np.asarray(frames[i])[selected]
            global_light = data.mean(axis=(1, 2))
            report[name] = dict(mean_brightness=round(float(global_light.mean()), 2),
                                global_step_p95=round(float(np.percentile(np.abs(np.diff(global_light)), 95)), 3),
                                max_waves=int(rows[selected, 4+i*5].max()),
                                max_wisps=int(rows[selected, 5+i*5].max()),
                                events=sum(chapter["start"] <= t < chapter["end"] for t in events[i]),
                                clipping=float((data >= 250).mean()))
        results[chapter["case"]] = report
    idle = np.asarray(frames[1])[:8*20]
    branch = current.tree_geometry()[1] > 0
    span = np.ptp(idle[:, branch, 0].astype(float), axis=0)
    results["acceptance"] = dict(
        idle_branch_red_span_p75=round(float(np.percentile(span, 75)), 2),
        render_ms_median=round(float(np.median(render_times[1])), 3),
        render_ms_p95=round(float(np.percentile(render_times[1], 95)), 3),
        max_wisps=int(rows[:, 10].max()), max_waves=int(rows[:, 9].max()),
    )
    assert results["acceptance"]["idle_branch_red_span_p75"] > 90
    assert rows[:8*20, 6].max() == 0, "Silence must not acquire a false audio envelope"
    assert results["acceptance"]["max_wisps"] <= 2
    assert results["acceptance"]["max_waves"] > 3
    assert results["acceptance"]["max_waves"] <= 40
    assert results["quiet_beat"]["living"]["events"] >= 13, results["quiet_beat"]
    assert results["music"]["living"]["events"] >= 13, results["music"]
    assert results["dense_notes"]["living"]["events"] >= 44,results["dense_notes"]
    assert max(section["living"]["clipping"] for key, section in results.items() if key != "acceptance") == 0
    for i, name in enumerate(("before", "living")):
        np.asarray(frames[i], dtype=np.uint8).tofile(OUT/(name+".rgb"))
    with wave.open(str(OUT/"test-music.wav"), "wb") as f:
        f.setnchannels(1); f.setsampwidth(2); f.setframerate(RATE)
        f.writeframes(np.concatenate(waveform).tobytes())
    meta = dict(fps=20, frames=len(frames[0]), duration=frame_no/60,
                coordinates=coordinates.round(5).tolist(), chapters=chapters,
                telemetry=telemetry, events=events, results=results)
    (OUT/"recording.json").write_text(json.dumps(meta, separators=(",", ":")), encoding="utf-8")
    (OUT/"test-results.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    # Contact sheet samples identical times; every pixel comes from the recording.
    sheet = Image.new("RGB", (1040, 4*450), (8, 11, 13))
    draw = ImageDraw.Draw(sheet)
    for row, stamp in enumerate((2., 5.5, 11., 20.)):
        index = int(stamp*20)
        for col in range(2):
            sheet.paste(draw_frame(frames[col][index], coordinates), (col*520, row*450+28))
        draw.text((20, row*450+7), f"{stamp:.1f}s   BEFORE", fill=(195, 180, 145))
        draw.text((540, row*450+7), "LIVING BRANCHES", fill=(250, 205, 112))
    sheet.save(OUT/"comparison.png")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    build()
