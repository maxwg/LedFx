"""
Tests for audio device persistence, most working mic selection, and hotplug recovery.
Based on LedFx PR #2087 and #1733 strategies.
"""

import time
import unittest
from unittest.mock import MagicMock, patch
import numpy as np

from ledfx.effects.audio import AudioInputSource
from ledfx.events import AudioDeviceChangeEvent, AudioDeviceListChangedEvent, Event


DEVICES_BEFORE = {
    0: "Windows WASAPI: Microphone (Realtek High Definition Audio)",
    5: "Windows WASAPI: Stereo Mix (Realtek High Definition Audio)",
    17: "Windows WASAPI: Speakers (Realtek High Definition Audio) [Loopback]",
    22: "Windows WASAPI: Headset Microphone (Singing Machine Microphone)",
}

DEVICES_AFTER_USB_ADDED = {
    0: "Windows WASAPI: Microphone (Realtek High Definition Audio)",
    3: "Windows WASAPI: USB Audio Interface",
    5: "Windows WASAPI: Stereo Mix (Realtek High Definition Audio)",
    18: "Windows WASAPI: Speakers (Realtek High Definition Audio) [Loopback]",
    23: "Windows WASAPI: Headset Microphone (Singing Machine Microphone)",
}

DEVICES_AFTER_REMOVAL = {
    0: "Windows WASAPI: Microphone (Realtek High Definition Audio)",
    5: "Windows WASAPI: Stereo Mix (Realtek High Definition Audio)",
    18: "Windows WASAPI: Speakers (Realtek High Definition Audio) [Loopback]",
}

DEVICES_TRUNCATED = {
    0: "Windows WASAPI: Microphone (Realtek High Def",
    17: "Windows WASAPI: Speakers (Realtek High Def",
}

LOOPBACK_NAME = "Windows WASAPI: Speakers (Realtek High Definition Audio) [Loopback]"
MIC_NAME = "Windows WASAPI: Headset Microphone (Singing Machine Microphone)"


def make_mock_ledfx(audio_config=None):
    mock = MagicMock()
    mock.config = {"audio": audio_config or {}}
    mock.config_dir = "/tmp/test_config"
    mock.events = MagicMock()
    return mock


def make_ais(config=None, ledfx=None):
    ais = object.__new__(AudioInputSource)
    ais._ledfx = ledfx or make_mock_ledfx(config)
    ais._config = dict(config or {})
    ais._callbacks = []
    ais._stream = None
    ais._is_activated = False
    ais._active_device_index = None
    ais._active_device_name = None
    ais._preferred_device_missing = False
    ais._shutting_down = False
    ais._watchdog_timer = None
    ais._timer = None
    ais._last_sample_at = None
    ais._audio_failures = 0
    ais._stalled_devices = {}
    ais._subscriber_threshold = 0
    ais.lock = MagicMock()
    ais.lock.__enter__ = MagicMock(return_value=ais.lock)
    ais.lock.__exit__ = MagicMock(return_value=None)
    return ais


class TestResolveDeviceFromName(unittest.TestCase):
    """Core resolution logic tests."""

    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_BEFORE)
    def test_resolve_name_matches_at_saved_index(self, mock_devices):
        """1. Name matches device at saved index - retained as-is."""
        config = {"audio_device": 22, "audio_device_name": MIC_NAME}
        ais = make_ais(config=config)
        ais._resolve_device_from_name()

        self.assertEqual(ais._config["audio_device"], 22)
        self.assertEqual(ais._config["audio_device_name"], MIC_NAME)
        self.assertFalse(ais._preferred_device_missing)

    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_AFTER_USB_ADDED)
    def test_resolve_name_found_at_different_index(self, mock_devices):
        """2. Device shifted to new index after USB insertion - update index, keep name."""
        ledfx = make_mock_ledfx({"audio_device": 22, "audio_device_name": MIC_NAME})
        config = {"audio_device": 22, "audio_device_name": MIC_NAME}
        ais = make_ais(config=config, ledfx=ledfx)
        ais._resolve_device_from_name()

        self.assertEqual(ais._config["audio_device"], 23)
        self.assertEqual(ais._config["audio_device_name"], MIC_NAME)
        self.assertFalse(ais._preferred_device_missing)

    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_AFTER_REMOVAL)
    @patch("sounddevice.check_input_settings", return_value=None)
    @patch.object(AudioInputSource, "rank_input_devices", return_value=[0, 18, 5])
    def test_resolve_name_not_found_device_removed(self, mock_rank, mock_check, mock_devices):
        """3. Disconnected preference keeps preferred name and falls back to best working mic."""
        config = {"audio_device": 22, "audio_device_name": MIC_NAME}
        ais = make_ais(config=config)
        ais._resolve_device_from_name()

        self.assertEqual(ais._config["audio_device_name"], MIC_NAME)
        self.assertTrue(ais._preferred_device_missing)
        # Fallback to working mic (index 0)
        self.assertEqual(ais._config["audio_device"], 0)

    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_AFTER_USB_ADDED)
    def test_resolve_name_reconnected_restores_original_selection(self, mock_devices):
        """4. When disconnected device is reconnected, it recovers automatically."""
        config = {"audio_device": 0, "audio_device_name": MIC_NAME}
        ais = make_ais(config=config)
        ais._preferred_device_missing = True
        ais._resolve_device_from_name()

        self.assertEqual(ais._config["audio_device"], 23)
        self.assertEqual(ais._config["audio_device_name"], MIC_NAME)
        self.assertFalse(ais._preferred_device_missing)

    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_TRUNCATED)
    def test_get_device_index_by_name_truncated(self, mock_devices):
        """5. Handles truncated device names safely."""
        full_name = "Windows WASAPI: Microphone (Realtek High Definition Audio)"
        found = AudioInputSource.get_device_index_by_name(full_name)
        self.assertEqual(found, 0)


class TestPartialUpdatePreservesDevice(unittest.TestCase):
    """Partial updates (delay, sample rate, etc.) must preserve device selection."""

    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_BEFORE)
    def test_delay_only_update_preserves_audio_device(self, mock_devices):
        ledfx = make_mock_ledfx()
        ais = make_ais(
            config={"audio_device": 22, "audio_device_name": MIC_NAME, "delay_ms": 0},
            ledfx=ledfx,
        )
        with patch.object(ais, "deactivate"):
            ais.update_config({"delay_ms": 150})

        self.assertEqual(ais._config["audio_device"], 22)
        self.assertEqual(ais._config["audio_device_name"], MIC_NAME)
        self.assertEqual(ais._config["delay_ms"], 150)


class TestWorkingMicRanking(unittest.TestCase):
    """Test ranking and scoring of microphones."""

    def test_rank_input_devices_prioritizes_mics_over_loopback(self):
        mock_devices = (
            {"name": "Microsoft Sound Mapper - Input", "hostapi": 0, "max_input_channels": 2},
            {"name": "Speakers [Loopback]", "hostapi": 1, "max_input_channels": 2},
            {"name": "USB Microphone", "hostapi": 1, "max_input_channels": 1},
            {"name": "Realtek Microphone", "hostapi": 2, "max_input_channels": 2},
        )
        mock_hostapis = (
            {"name": "MME"},
            {"name": "Windows WASAPI"},
            {"name": "Windows WDM-KS"},
        )

        with patch.object(AudioInputSource, "query_devices", return_value=mock_devices), \
             patch.object(AudioInputSource, "query_hostapis", return_value=mock_hostapis), \
             patch.object(AudioInputSource, "valid_device_indexes", return_value=(0, 1, 2, 3)):
            ranked = AudioInputSource.rank_input_devices(prefer_mic=True)
            # Index 2 (WASAPI USB Microphone) should be ranked first among mics
            self.assertEqual(ranked[0], 2)
            # Loopback should be ranked last when prefer_mic is True
            self.assertIn(1, ranked)
            self.assertGreater(ranked.index(1), ranked.index(2))


class TestHotplugAndDisconnectRecovery(unittest.TestCase):
    """Test device disconnect and reconnect lifecycle."""

    def test_hotplug_closes_stream_and_reopens_preferred_device(self):
        ais = make_ais({"audio_device": 22, "audio_device_name": MIC_NAME})
        old_stream = MagicMock()
        new_stream = MagicMock()
        ais._stream = old_stream
        ais._is_activated = True

        def open_stream(index):
            self.assertEqual(index, 23)
            old_stream.close.assert_called_once()
            ais._stream = new_stream
            ais._active_device_index = index
            ais._active_device_name = MIC_NAME

        with (
            patch.object(AudioInputSource, "_stream", old_stream),
            patch.object(AudioInputSource, "_audio_stream_active", True),
            patch.object(AudioInputSource, "_last_active", 22),
            patch.object(AudioInputSource, "_last_device_name", MIC_NAME),
            patch.object(AudioInputSource, "input_devices", return_value=DEVICES_AFTER_USB_ADDED),
            patch.object(ais, "valid_device_indexes", return_value=DEVICES_AFTER_USB_ADDED),
            patch.object(ais, "_prepare_audio"),
            patch.object(ais, "_schedule_watchdog"),
            patch.object(ais, "_open_audio_stream", side_effect=open_stream),
            patch("sounddevice._terminate"),
            patch("sounddevice._initialize"),
        ):
            result = ais.handle_device_list_change()
            self.assertTrue(result["active"])
            self.assertIs(ais._stream, new_stream)
            self.assertEqual(result["device"], 23)

    @patch.object(AudioInputSource, "refresh_device_list", return_value=True)
    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_AFTER_REMOVAL)
    @patch("sounddevice.check_input_settings", return_value=None)
    @patch.object(AudioInputSource, "rank_input_devices", return_value=[0, 18, 5])
    def test_handle_device_list_change_falls_back_when_unplugged(
        self, mock_rank, mock_check, mock_devices, mock_refresh
    ):
        ais = make_ais(config={"audio_device": 22, "audio_device_name": MIC_NAME})
        with patch.object(ais, "activate") as mock_activate:
            ais.handle_device_list_change()
            self.assertTrue(ais._preferred_device_missing)
            self.assertEqual(ais._config["audio_device_name"], MIC_NAME)
            self.assertEqual(ais._config["audio_device"], 0)
            mock_activate.assert_called_once()

    @patch.object(AudioInputSource, "refresh_device_list", return_value=True)
    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_AFTER_USB_ADDED)
    def test_handle_device_list_change_recovers_reconnected_device(
        self, mock_devices, mock_refresh
    ):
        ais = make_ais(config={"audio_device": 0, "audio_device_name": MIC_NAME})
        ais._preferred_device_missing = True
        with patch.object(ais, "activate") as mock_activate:
            ais.handle_device_list_change()
            self.assertFalse(ais._preferred_device_missing)
            self.assertEqual(ais._config["audio_device_name"], MIC_NAME)
            self.assertEqual(ais._config["audio_device"], 23)
            mock_activate.assert_called_once()




class TestAudioSampleProcessing(unittest.TestCase):
    """Test sample callback downmixing and buffer handling."""

    def test_stereo_downmixed_to_mono(self):
        from ledfx.effects.melbank import MIC_RATE
        out_len = MIC_RATE // 60
        ais = make_ais(config={"sample_rate": 60, "mic_rate": 44100})
        ais.resampler = MagicMock()
        ais.resampler.process = lambda s, ratio: s
        ais.delay_queue = None
        ais.pre_process_audio = MagicMock()
        ais._invalidate_caches = MagicMock()
        ais._invoke_callbacks = MagicMock()

        # Simulated stereo frame (frames x 2)
        stereo_data = np.zeros((out_len, 2), dtype=np.float32)
        stereo_data[:, 0] = 0.8
        stereo_data[:, 1] = 0.2
        ais._audio_sample_callback(stereo_data, out_len, None, None)

        self.assertIsNotNone(ais._last_sample_at)
        expected = np.full(out_len, 0.5, dtype=np.float32)
        np.testing.assert_array_almost_equal(ais._raw_audio_sample, expected)


class TestAudioWatchdog(unittest.TestCase):
    """Test background watchdog detecting stream stalls and disconnects."""

    def test_watchdog_detects_zero_sample_stall(self):
        ais = make_ais(config={"audio_device": 22, "audio_device_name": MIC_NAME})
        ais._is_activated = True
        ais._active_device_name = MIC_NAME
        mock_stream = MagicMock()
        mock_stream.active = True
        ais._stream = mock_stream
        ais._callbacks = [MagicMock()]
        ais._subscriber_threshold = 0

        # Simulate last sample received 4.0 seconds ago (stalled stream)
        ais._last_sample_at = time.monotonic() - 4.0

        with patch.object(ais, "handle_device_list_change") as mock_handle:
            ais._check_audio_health()
            self.assertFalse(ais._is_activated)
            mock_stream.stop.assert_called_once()
            mock_handle.assert_called_once()
            self.assertGreater(ais._stalled_devices[MIC_NAME], time.monotonic())
            with (
                patch.object(AudioInputSource, "input_devices", return_value=DEVICES_BEFORE),
                patch.object(ais, "_open_audio_stream") as open_stream,
            ):
                self.assertFalse(ais.try_open_device(22))
                open_stream.assert_not_called()

    def test_watchdog_detects_preferred_device_reconnected(self):
        ais = make_ais(config={"audio_device": 0, "audio_device_name": MIC_NAME})
        ais._is_activated = True
        ais._active_device_index = 0
        ais._preferred_device_missing = True
        mock_stream = MagicMock()
        mock_stream.active = True
        ais._stream = mock_stream
        ais._last_sample_at = time.monotonic()
        ais._callbacks = [MagicMock()]
        ais._subscriber_threshold = 0

        # Preferred device is now visible again in input_devices
        with patch.object(ais, "get_device_index_by_name", return_value=23),              patch.object(ais, "handle_device_list_change") as mock_handle:
            ais._check_audio_health()
            self.assertFalse(ais._is_activated)
            mock_stream.stop.assert_called_once()
            mock_handle.assert_called_once()


class TestExplicitDeviceSelection(unittest.TestCase):
    """Test explicitly changing audio device via API or config."""

    @patch.object(AudioInputSource, "input_devices", return_value=DEVICES_BEFORE)
    def test_explicit_selection_updates_name_and_clears_missing(self, mock_devices):
        ais = make_ais(config={"audio_device": 0, "audio_device_name": "Old Device"})
        ais._preferred_device_missing = True
        with patch.object(ais, "deactivate"), patch.object(ais, "activate"):
            ais.update_config({"audio_device": 22})

        self.assertEqual(ais._config["audio_device"], 22)
        self.assertEqual(ais._config["audio_device_name"], DEVICES_BEFORE[22])
        self.assertFalse(ais._preferred_device_missing)


class TestPortAudioRefreshSafety(unittest.TestCase):
    """Test safety of PortAudio termination/reinitialization."""

    def test_refresh_stops_active_stream_before_terminating(self):
        mock_stream = MagicMock()
        AudioInputSource._stream = mock_stream
        AudioInputSource._audio_stream_active = True
        AudioInputSource._activating = False

        with patch("sounddevice._terminate") as mock_term,              patch("sounddevice._initialize") as mock_init:
            was_active = AudioInputSource.refresh_device_list()

            self.assertTrue(was_active)
            mock_stream.stop.assert_called_once()
            mock_stream.close.assert_called_once()
            mock_term.assert_called_once()
            mock_init.assert_called_once()
            self.assertFalse(AudioInputSource._audio_stream_active)


if __name__ == '__main__':
    unittest.main()
