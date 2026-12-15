"""Focused offline checks; does not contact or change LEDs."""
import asyncio
import logging.handlers
from datetime import datetime
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

import numpy as np
from scripts.windows_startup import lights_on, apply_hours
from ledfx.effects.chromance_effect_erdtree import ChromanceRippleEffect
from ledfx.effects.audio import AudioInputSource, MIC_RATE
from ledfx.api.audio_devices import AudioDevicesEndpoint


class StartupTests(unittest.TestCase):
    def test_boundaries_and_sleep_resume(self):
        for hour, minute, second, expected in [
            (0, 0, 0, False), (8, 29, 59, False), (8, 30, 0, True),
            (9, 0, 0, True), (21, 29, 59, True), (21, 30, 0, False),
            (23, 59, 59, False),
        ]:
            self.assertEqual(lights_on(datetime(2026, 10, 9, hour, minute, second)), expected)
        self.assertTrue(lights_on(datetime(2026, 10, 10, 8, 31)))

    def test_all_leds_black_then_saved_erdtree(self):
        saved = {"type": "chromance_effect_erdtree", "config": {"speed": 10}}
        settings = {"day_effects": {"tree": saved}}
        virtuals = {"paused": False, "virtuals": {"tree": {}, "extra": {"active": True}}}
        with patch("scripts.windows_startup.api") as api:
            apply_hours(settings, False, virtuals)
            effects = [c.args[3] for c in api.call_args_list if c.args[2] == "POST"]
            self.assertEqual(len(effects), 2)
            self.assertTrue(all(e["config"]["color"] == "#000000" for e in effects))
            api.reset_mock()
            apply_hours(settings, True, virtuals)
            self.assertEqual(api.call_args_list[0].args[3], saved)


class AnimationTests(unittest.TestCase):
    def effect(self):
        obj = SimpleNamespace(_config={"heat_amount": 1.0})
        obj.lightPixels = lambda pixels, indexes, color: ChromanceRippleEffect.lightPixels(obj, pixels, indexes, color)
        ChromanceRippleEffect.on_activate(obj, 560)
        return obj

    def test_layout_guard(self):
        with self.assertRaises(ValueError):
            ChromanceRippleEffect.on_activate(SimpleNamespace(), 559)

    def test_loud_audio_keeps_trails_bounded(self):
        obj = self.effect()
        obj.volumeHistory[0] = 100
        with patch("ledfx.effects.chromance_effect_erdtree.randint", return_value=0):
            for frame in range(300):
                ChromanceRippleEffect.render(obj)
                self.assertTrue(np.isfinite(obj.pixels).all())
                self.assertGreaterEqual(obj.pixels.min(), 0)
                # Raw values retain headroom for LedFx brightness/blur;
                # final clipping belongs to Virtual.assemble_frame.
                self.assertLessEqual(obj.pixels.max(), (255 * 2.5 + 120) * 11)
                self.assertLessEqual(obj.r.max(), 255)

    def test_heat_does_not_amplify_trail_buffer(self):
        obj = self.effect()
        obj.r[:] = 100
        obj.heat = 1
        obj.volumeHistory[0] = 100
        with patch("ledfx.effects.chromance_effect_erdtree.randint", return_value=1):
            ChromanceRippleEffect.render(obj)
        np.testing.assert_allclose(obj.r, 94)
        self.assertEqual(obj.pixels.shape, (560, 3))
        self.assertTrue(obj.pixels.any())


class AudioTests(unittest.TestCase):
    def test_stereo_mix_and_web_audio_bytes(self):
        count = MIC_RATE // 60
        obj = SimpleNamespace(
            _config={"sample_rate": 60}, delay_queue=None,
            pre_process_audio=Mock(), _invalidate_caches=Mock(),
            _invoke_callbacks=Mock(), resampler=Mock(),
        )
        stereo = np.column_stack([np.ones(count), np.zeros(count)]).astype(np.float32)
        AudioInputSource._audio_sample_callback(obj, stereo, count, None, None)
        np.testing.assert_array_equal(obj._raw_audio_sample, np.full(count, 0.5))
        obj.resampler.process.assert_not_called()
        mono = np.full(count, 0.25, dtype=np.float32)
        AudioInputSource._audio_sample_callback(obj, mono.tobytes(), count, None, None)
        np.testing.assert_array_equal(obj._raw_audio_sample, mono)

    def test_device_api_persists_selected_input_and_returns_response(self):
        config = {"audio": {"audio_device": 1}}
        request = SimpleNamespace(json=AsyncMock(return_value={"index": 9}))
        audio = SimpleNamespace(update_config=Mock())
        endpoint = SimpleNamespace(
            _ledfx=SimpleNamespace(config=config, config_dir="unused", audio=audio),
            request_success=AsyncMock(return_value="success"),
        )
        with patch.object(AudioInputSource, "valid_device_indexes", return_value=(1, 9)):
            with patch.object(AudioInputSource, "input_devices",
                              return_value={1: "MME: Remote Audio", 9: "Windows WASAPI: Remote Audio"}):
                with patch("ledfx.api.audio_devices.save_config"):
                    response = asyncio.run(AudioDevicesEndpoint.put(endpoint, request))
        self.assertEqual(response, "success")
        self.assertEqual(config["audio"]["audio_device"], 9)
        self.assertEqual(config["audio"]["audio_device_name"], "Windows WASAPI: Remote Audio")
        audio.update_config.assert_called_once()


if __name__ == "__main__":
    unittest.main(verbosity=2)
