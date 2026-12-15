"""Simulated audio lifecycle checks. Never opens a hardware audio stream."""
import logging.handlers
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

import ledfx.effects.audio as audio


class Timer:
    instances = []

    def __init__(self, interval, callback, args=()):
        self.interval, self.callback, self.args = interval, callback, args
        self.cancelled = False
        self.daemon = False
        self.instances.append(self)

    def start(self):
        pass

    def cancel(self):
        self.cancelled = True


class Stream:
    instances = []
    fail_start = False
    fail_close = False
    fail_devices = set()

    def __init__(self, **kwargs):
        self.device = kwargs["device"]
        self.active = False
        self.closed = False
        self.instances.append(self)

    def start(self):
        if self.fail_start or self.device in self.fail_devices:
            raise audio.sd.PortAudioError("vanished Remote Audio")
        self.active = True

    def stop(self):
        self.active = False
        if self.fail_close:
            raise OSError("endpoint vanished")

    def close(self):
        self.closed = True
        if self.fail_close:
            raise OSError("endpoint vanished")


def core():
    return SimpleNamespace(
        config={"melbanks": {"coeffs_type": "matt_mel"}},
        events=SimpleNamespace(add_listener=lambda *args: None,
                               fire_event=lambda *args: None),
        dev_enabled=lambda: False,
    )


def run():
    clock = SimpleNamespace(now=100.0)
    state = SimpleNamespace(devices=())
    default = SimpleNamespace(device={"input": -1, "output": -1})
    device = {"name": "Remote Audio", "hostapi": 0,
              "max_input_channels": 1, "default_samplerate": 44100}
    with patch.object(audio.sd, "query_devices", side_effect=lambda: state.devices), \
         patch.object(audio.sd, "query_hostapis", return_value=({"name": "MME"},)), \
         patch.object(audio.sd, "default", default), \
         patch.object(audio.sd, "InputStream", Stream), \
         patch.object(audio.threading, "Timer", Timer), \
         patch.object(audio.time, "monotonic", side_effect=lambda: clock.now):
        ledfx = core()
        source = audio.AudioAnalysisSource(ledfx, {"audio_device": None})
        ledfx.audio = source
        callback_calls = []
        callback = lambda: callback_calls.append(1)
        source.subscribe(callback)
        source.subscribe(callback)
        assert source._callbacks.count(callback) == 1
        assert not source._is_activated
        sample_count = audio.MIC_RATE // source._config["sample_rate"]
        assert source._raw_audio_sample.shape == (sample_count,)
        assert np.all(source._raw_audio_sample == 0)
        assert source._retry_timer.daemon and source._retry_timer.interval == 5

        # Base effect activation survives missing audio and subscribes once.
        effect = object.__new__(audio.AudioReactiveEffect)
        effect._ledfx = ledfx
        with patch.object(audio.Effect, "activate"):
            effect.activate(None)
            effect.activate(None)
        assert source._callbacks.count(effect._audio_data_updated) == 1
        source.unsubscribe(effect._audio_data_updated)

        # Vanished endpoint fails to open AND close; retries remain bounded.
        state.devices = (device, dict(device, name="Default Input"))
        default.device.update(input=1, output=-1)
        Stream.fail_start = Stream.fail_close = True
        source.update_config({"audio_device": 0})
        assert [stream.device for stream in Stream.instances[-2:]] == [0, 1]
        clock.now += 6
        source._check_audio()
        assert not source._is_activated
        attempts = len(Stream.instances)
        source.subscribe(callback)
        assert len(Stream.instances) == attempts
        assert all(stream.closed for stream in Stream.instances)

        # Same endpoint reconnects: next eligible check opens exactly once.
        Stream.fail_start = Stream.fail_close = False
        clock.now += 6
        source._check_audio()
        assert source._is_activated and source._stream.active
        assert len(Stream.instances) == attempts + 1

        # A catalog refresh must NEVER terminate an existing PortAudio stream.
        with patch.object(audio.sd,"_terminate") as terminate, \
             patch.object(audio.sd,"_initialize") as initialize:
            assert not source.refresh_devices()["refreshed"]
            terminate.assert_not_called()
            initialize.assert_not_called()

        # Inactive streams close before reopening; stereo downmix is retained.
        source._stream.active = False
        previous = source._stream
        clock.now += 6
        source._check_audio()
        assert previous.closed and source._is_activated
        source._audio_sample_callback(np.ones((sample_count, 2), np.float32), sample_count, None, None)
        assert np.all(source._raw_audio_sample == 1)

        # Named preference follows reindexed device and never treats -1 as last.
        source.update_config({"audio_device": 0, "audio_device_name": "MME: Remote Audio"})
        assert source._active_device_index == 0
        source.unsubscribe(callback)
        assert source._retry_timer is None
        stale_generation = source._recovery_generation - 1
        source._check_audio(stale_generation)
        source.check_and_deactivate()
        assert source._stream is None
        other = audio.AudioInputSource(core(), {})
        assert callback not in other._callbacks
        source._shutting_down = True
        source.subscribe(callback)
        assert source._retry_timer is None and not source._is_activated
        other.deactivate()
        # Failed device enumeration and a clean install also leave valid DSP.
        with patch.object(audio.sd, "query_devices", side_effect=audio.sd.PortAudioError("not initialized")):
            empty_core = core()
            empty_core.config = {}
            unavailable = audio.AudioInputSource(empty_core, {})
            unavailable.subscribe(callback)
            assert not unavailable._is_activated
            unavailable.deactivate()
        # Explicit microphone fallback never silently selects output loopback.
        state.devices = (
            device, dict(device, name="Local Microphone"),
            dict(device, name="Speakers", max_input_channels=0),
            dict(device, name="Speakers [Loopback]", max_input_channels=2),
        )
        default.device.update(input=1, output=2)
        Stream.fail_devices = {0}
        preferred = {"audio_device": 0, "audio_device_name": "MME: Remote Audio",
                     "prefer_default_input": True}
        microphone = audio.AudioInputSource(core(), preferred)
        before = len(Stream.instances)
        microphone.subscribe(callback)
        assert [s.device for s in Stream.instances[before:]] == [0, 1]
        assert microphone._active_device_index == 1
        microphone.deactivate()
        default.device["input"] = -1
        unavailable_mic = audio.AudioInputSource(core(), preferred)
        before = len(Stream.instances)
        unavailable_mic.subscribe(callback)
        assert [s.device for s in Stream.instances[before:]] == [0]
        assert not unavailable_mic._is_activated
        unavailable_mic.deactivate()
        unnamed = audio.AudioInputSource(core(), {"audio_device": None, "prefer_default_input": True})
        before = len(Stream.instances)
        unnamed.subscribe(callback)
        assert len(Stream.instances) == before and not unnamed._is_activated
        unnamed.deactivate()
        normal = audio.AudioInputSource(core(), dict(preferred, prefer_default_input=False))
        before = len(Stream.instances)
        normal.subscribe(callback)
        assert [s.device for s in Stream.instances[before:]] == [0, 3]
        assert normal._active_device_index == 3
        normal.deactivate()
        Stream.fail_devices = set()

        # RDP appears in a newly enumerated catalog: recover only audio, keeping
        # the exact subscribers (and therefore animation instances) alive.
        source._shutting_down = False
        source.deactivate()
        state.devices = ()
        default.device.update(input=-1, output=-1)
        source.subscribe(callback)
        before_callbacks = tuple(source._callbacks)
        def enumerate_new():
            state.devices = (device,)
            default.device["input"] = 0
        with patch.object(audio.sd,"_initialized",1), \
             patch.object(audio.sd,"_terminate") as terminate, \
             patch.object(audio.sd,"_initialize",side_effect=enumerate_new) as initialize:
            assert source.refresh_devices() == {"refreshed":True,"input_available":True}
            terminate.assert_called_once()
            initialize.assert_called_once()
            assert tuple(source._callbacks) == before_callbacks
        source.deactivate()
    print("PASS: no-device effect activation, bounded failed-open cleanup, reconnect, "
          "disconnect, stereo, named selection, callback isolation, shutdown, INPUT-only fallback")


if __name__ == "__main__":
    run()
