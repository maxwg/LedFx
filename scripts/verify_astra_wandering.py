"""Exercise connected random paths, multicolor spawning, bounds and quiet rollback."""
import json
import time
from unittest.mock import patch
import numpy as np
from scripts.verify_astra import CLOCK, Audio, create, step, module, preview


def main():
    with patch.object(module, "monotonic", lambda: CLOCK.now):
        CLOCK.now = 1000
        effect, calm, calm2 = create(), create(), create()
        effect._config["wander_amount"] = .8
        effect._rng = np.random.default_rng(71329)
        coordinates, _ = module.tree_geometry()
        timing, colors, peak_count = [], set(), 0
        idle_spawn = False
        for frame in range(1200):
            age = frame/30
            beat = np.exp(-((age % .55)/.07)**2) if age > 3 else 0
            audio = Audio(.002+.025*beat if age > 3 else 0, (beat, .3, .4))
            CLOCK.now = 1000+age
            effect.audio_data_updated(audio)
            start=time.perf_counter_ns()
            effect.render()
            timing.append((time.perf_counter_ns()-start)/1000)
            assert np.isfinite(effect.pixels).all()
            assert 0 <= effect.pixels.min() <= effect.pixels.max() <= 255
            assert len(effect._wanderers) <= 12
            peak_count=max(peak_count,len(effect._wanderers))
            for birth, leds, positions, color, speed, strength in effect._wanderers:
                assert len(leds) <= 112
                assert len(np.unique(leds)) == len(leds)
                # Every neighboring point must follow a physical LED edge/joint.
                assert np.max(np.linalg.norm(np.diff(coordinates[leds],axis=0),axis=1)) < .09
                colors.add(tuple(color))
            if age < 3 and effect._wanderers:
                idle_spawn = True
            if frame < 240:
                np.testing.assert_array_equal(step(calm,age,audio), step(calm2,age,audio))
        assert idle_spawn and len(colors) == 6 and peak_count > 5
        effect._config["wander_amount"]=0
        step(effect,40.1,Audio())
        assert not effect._wanderers
        print(json.dumps({"palette_colors_seen":len(colors),"max_simultaneous_streaks":peak_count,
                          "render_us_median":round(float(np.median(timing)),2),
                          "render_us_p95":round(float(np.percentile(timing,95)),2),
                          "connected_paths":True,"spawns_in_silence":idle_spawn,
                          "calm_rollback":True},indent=2))
        preview(wander=.8)


if __name__=="__main__":
    main()
