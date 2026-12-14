import logging
import os
import queue
import threading
import time
from collections import deque
from functools import cached_property, lru_cache

import aubio
import numpy as np
import samplerate
import sounddevice as sd
import voluptuous as vol

import ledfx.api.websocket
from ledfx.api.websocket import WEB_AUDIO_CLIENTS, WebAudioStream
from ledfx.config import save_config
from ledfx.effects import Effect
from ledfx.effects.math import ExpFilter
from ledfx.effects.melbank import FFT_SIZE, MIC_RATE, Melbanks
from ledfx.events import (
    AudioDeviceChangeEvent,
    AudioDeviceListChangedEvent,
    AudioSourceErrorEvent,
    Event,
)

_LOGGER = logging.getLogger(__name__)

MIN_MIDI = 21
MAX_MIDI = 108
AUDIO_STALL_SECONDS = 3.5
AUDIO_STALL_RETRY_SECONDS = 30.0


class AudioInputSource:
    _audio_stream_active = False
    _audio = None
    _stream = None
    _callbacks = []
    _audioWindowSize = 4
    _processed_audio_sample = None
    _volume = -90
    _volume_filter = ExpFilter(-90, alpha_decay=0.99, alpha_rise=0.99)
    _subscriber_threshold = 0
    _timer = None
    _watchdog_timer = None
    _last_active = None
    _last_device_name = None
    _class_lock = threading.RLock()
    _activating = False
    _device_list_cache = None

    @classmethod
    def refresh_device_list(cls):
        """
        Force sounddevice/PortAudio to rescan audio devices.
        PortAudio caches the device list at initialization, so hotplugged USB
        devices are only discovered after re-initialization.

        Active streams are safely stopped before PortAudio is terminated.
        """
        deadline = time.monotonic() + 10.0
        while True:
            with cls._class_lock:
                if not cls._activating:
                    cls._activating = True
                    break
            if time.monotonic() > deadline:
                _LOGGER.warning(
                    "Timed out waiting for activation before audio device list refresh"
                )
                return False
            time.sleep(0.05)

        try:
            stream_to_close = None
            with cls._class_lock:
                was_active = cls._audio_stream_active
                if was_active:
                    _LOGGER.info("Stopping audio stream before device list refresh...")
                    stream_to_close = cls._stream
                    cls._stream = None
                    cls._audio_stream_active = False

            if stream_to_close is not None:
                for op in (stream_to_close.stop, stream_to_close.close):
                    try:
                        op()
                    except Exception as e:
                        _LOGGER.debug("Error closing stream during refresh: %s", e)

            try:
                sd._terminate()
                sd._initialize()
                cls._device_list_cache = None
                _LOGGER.info("Audio device list refreshed successfully")
            except Exception as e:
                _LOGGER.warning("Failed to refresh audio device list: %s", e)

            return was_active
        finally:
            with cls._class_lock:
                cls._activating = False

    @staticmethod
    def query_hostapis():
        try:
            return sd.query_hostapis() + ({"name": "WEB AUDIO"},)
        except (sd.PortAudioError, OSError):
            return ({"name": "WEB AUDIO"},)

    @staticmethod
    def query_devices():
        try:
            devices = sd.query_devices()
        except (sd.PortAudioError, OSError):
            devices = ()
        return devices + tuple(
            {
                "hostapi": len(AudioInputSource.query_hostapis()) - 1,
                "name": f"{client}",
                "max_input_channels": 1,
                "client": client,
            }
            for client in WEB_AUDIO_CLIENTS
        )

    @staticmethod
    def input_devices():
        hostapis = AudioInputSource.query_hostapis()
        devices = AudioInputSource.query_devices()
        return {
            idx: f"{hostapis[device['hostapi']]['name']}: {device['name']}"
            for idx, device in enumerate(devices)
            if (
                device.get("max_input_channels", 0) > 0
                and "asio" not in device.get("name", "").lower()
            )
        }

    @staticmethod
    def valid_device_indexes():
        return tuple(AudioInputSource.input_devices().keys())

    @staticmethod
    def audio_input_device_exists():
        return len(AudioInputSource.valid_device_indexes()) > 0

    @classmethod
    def get_device_index_by_name(cls, device_name: str) -> int:
        """
        Find device index by name string.
        Tries exact match first, then longest substring match (handling PortAudio truncation).
        """
        if not device_name:
            return -1

        devices = cls.input_devices()

        # Exact match
        for key, value in devices.items():
            if device_name == value:
                return key

        # Partial / truncated match (handle driver name truncation)
        best_match_idx = -1
        best_match_len = 0
        for key, value in devices.items():
            if device_name in value or value in device_name:
                match_len = min(len(device_name), len(value))
                if match_len > best_match_len:
                    best_match_idx = key
                    best_match_len = match_len

        if best_match_idx != -1:
            _LOGGER.debug(
                "Matched device by partial name: '%s' -> '%s' (index %s)",
                device_name,
                devices.get(best_match_idx),
                best_match_idx,
            )
            return best_match_idx

        return -1

    @classmethod
    def rank_input_devices(cls, prefer_mic=True, require_loopback=False):
        """
        Rank all available input devices to always select the most working mic.

        Ranking factors:
        1. Host API reliability: WASAPI > DirectSound > MME > WDM-KS
           (WDM-KS is penalized because it frequently stalls on 0 frames or locks exclusively).
        2. Device type:
           If prefer_mic: prioritize devices with 'Microphone', 'Mic', 'Headset', 'USB',
                          deprioritize '[Loopback]'.
           If require_loopback: prioritize '[Loopback]'.
        3. OS Default Input status: bonus score if designated as OS default input.
        """
        devices = cls.query_devices()
        hostapis = cls.query_hostapis()
        valid = cls.valid_device_indexes()

        default_input_idx = None
        try:
            default_input_idx = sd.default.device["input"]
        except (sd.PortAudioError, OSError, KeyError, TypeError):
            pass

        scores = []
        for idx in valid:
            if idx >= len(devices):
                continue
            d = devices[idx]
            name = d.get("name", "").lower()
            api_name = hostapis[d["hostapi"]]["name"] if d["hostapi"] < len(hostapis) else ""

            score = 0

            # Host API scoring
            if "wasapi" in api_name.lower():
                score += 40
            elif "directsound" in api_name.lower():
                score += 30
            elif "mme" in api_name.lower():
                score += 20
            elif "wdm-ks" in api_name.lower():
                # WDM-KS exclusive mode often hangs or delivers 0 frames in PortAudio
                score -= 20

            # Default device bonus
            if idx == default_input_idx:
                score += 35

            # Name / capability scoring
            is_loopback = "[loopback]" in name or "loopback" in name
            if require_loopback:
                if is_loopback:
                    score += 100
                else:
                    score -= 50
            elif prefer_mic:
                if is_loopback:
                    score -= 60
                if any(w in name for w in ("microphone", "mic")):
                    score += 50
                elif any(w in name for w in ("headset", "singing machine", "usb")):
                    score += 40
                elif any(w in name for w in ("input", "realtek")):
                    score += 20
                if "mapper" in name:
                    score -= 15

            scores.append((score, idx))

        scores.sort(key=lambda s: s[0], reverse=True)
        return [idx for _, idx in scores]

    @classmethod
    def default_device_index(cls, prefer_mic=False):
        """
        Determine default device index.
        If prefer_mic is False, checks for WASAPI Loopback first.
        Otherwise (or if Loopback is not found), chooses the best working real microphone.
        """
        try:
            device_list = sd.query_devices()
            default_output_device = sd.default.device["output"]
            default_input_device_idx = sd.default.device["input"]
        except (sd.PortAudioError, OSError):
            return None

        valid = cls.valid_device_indexes()

        if not prefer_mic and 0 <= default_output_device < len(device_list):
            target_device = f"{device_list[default_output_device]['name']} [Loopback]"
            for device_index, device in enumerate(device_list):
                if device_index in valid and device.get("name") == target_device:
                    _LOGGER.debug("Default loopback device found: %s", device["name"])
                    return device_index

        if default_input_device_idx in valid:
            return default_input_device_idx

        ranked = cls.rank_input_devices(prefer_mic=prefer_mic)
        if ranked:
            return ranked[0]

        return next(iter(valid), None)

    @staticmethod
    def device_index_validator(val):
        valid = AudioInputSource.valid_device_indexes()
        if val in valid:
            return val
        return AudioInputSource.default_device_index()

    @staticmethod
    @property
    def AUDIO_CONFIG_SCHEMA():
        default_device_index = AudioInputSource.default_device_index()
        return vol.Schema(
            {
                vol.Optional("sample_rate", default=60): int,
                vol.Optional("mic_rate", default=44100): int,
                vol.Optional("fft_size", default=FFT_SIZE): int,
                vol.Optional("min_volume", default=0.2): vol.All(
                    vol.Coerce(float), vol.Range(min=0.0, max=10.0)
                ),
                vol.Optional(
                    "audio_device", default=default_device_index
                ): AudioInputSource.device_index_validator,
                vol.Optional("audio_device_name", default=""): str,
                vol.Optional("prefer_default_input", default=False): bool,
                vol.Optional(
                    "delay_ms",
                    default=0,
                    description="Add a delay to LedFx's output to sync with your audio. Useful for Bluetooth devices which typically have a short audio lag.",
                ): vol.All(vol.Coerce(int), vol.Range(min=0, max=5000)),
            },
            extra=vol.ALLOW_EXTRA,
        )

    def __init__(self, ledfx, config):
        self._ledfx = ledfx
        self.lock = threading.RLock()
        self._callbacks = []
        self._stream = None
        self._is_activated = False
        self._timer = None
        self._watchdog_timer = None
        self._active_device_index = None
        self._active_device_name = None
        self._preferred_device_missing = False
        self._shutting_down = False
        self._last_sample_at = None
        self._audio_failures = 0
        self._stalled_devices = {}
        self._volume_filter = ExpFilter(-90, alpha_decay=0.99, alpha_rise=0.99)
        self.update_config(config)

        def shutdown_event(e):
            self._shutting_down = True
            self._cancel_watchdog()
            if self._timer is not None:
                self._timer.cancel()
            self._timer = threading.Timer(0.5, self.deactivate)
            self._timer.daemon = True
            self._timer.start()

        self._ledfx.events.add_listener(shutdown_event, Event.LEDFX_SHUTDOWN)

    def _resolve_device_from_name(self):
        """
        Resolve the audio device by name from config.
        Called at startup / config-update to handle index drift across restarts and reconnects.
        """
        saved_name = self._config.get("audio_device_name")
        saved_idx = self._config.get("audio_device")

        devices = self.input_devices()

        if saved_name:
            # 1. Fast path: saved index matches preferred name
            if saved_idx in devices and devices[saved_idx] == saved_name:
                self._preferred_device_missing = False
                _LOGGER.debug("Audio device '%s' confirmed at index %s", saved_name, saved_idx)
                return

            # 2. Index shifted: search by name
            found_idx = self.get_device_index_by_name(saved_name)
            if found_idx != -1:
                _LOGGER.info(
                    "Audio device '%s' moved from index %s to %s",
                    saved_name, saved_idx, found_idx,
                )
                self._config["audio_device"] = found_idx
                self._preferred_device_missing = False
                self._persist_config()
                return

            # 3. Preferred device not found: device disconnected / unavailable
            _LOGGER.warning(
                "Preferred audio device '%s' not found. Using most working fallback mic.",
                saved_name,
            )
            self._preferred_device_missing = True
            fallback_idx = self.find_best_working_device()
            self._config["audio_device"] = fallback_idx
            self._persist_config()
            return

        # No name saved (legacy config or first run)
        if saved_idx not in devices:
            fallback_idx = self.find_best_working_device()
            self._config["audio_device"] = fallback_idx
            self._persist_config()

    @classmethod
    def find_best_working_device_for_system(cls, prefer_mic=True, preferred_name=None):
        """
        Find the most working audio input device on the system, testing candidates
        to guarantee it can actually open and stream audio.
        """
        valid = cls.valid_device_indexes()

        candidates = []
        if preferred_name:
            p_idx = cls.get_device_index_by_name(preferred_name)
            if p_idx in valid:
                candidates.append(p_idx)

        for c in cls.rank_input_devices(prefer_mic=prefer_mic):
            if c not in candidates:
                candidates.append(c)

        # Probe candidate devices to find the first one passing settings check
        for cand in candidates:
            try:
                d = sd.query_devices(cand)
                samplerate_val = int(d.get("default_samplerate", 44100))
                sd.check_input_settings(device=cand, channels=1, samplerate=samplerate_val)
                return cand
            except Exception as e:
                _LOGGER.debug("Candidate device [%s] probe failed: %s", cand, e)
                continue

        return candidates[0] if candidates else cls.default_device_index(prefer_mic=prefer_mic)

    def find_best_working_device(self, prefer_mic=None):
        """
        Find the most working audio input device, testing candidates to guarantee
        it can actually open and stream audio.
        """
        if prefer_mic is None:
            prefer_mic = (
                self._config.get("prefer_default_input", True)
                if hasattr(self, "_config") and isinstance(self._config, dict)
                else True
            )

        preferred_name = (
            self._config.get("audio_device_name")
            if hasattr(self, "_config") and isinstance(self._config, dict)
            else None
        )
        return self.find_best_working_device_for_system(
            prefer_mic=prefer_mic, preferred_name=preferred_name
        )

    def _persist_config(self):
        """Sync audio config to central config and save to disk."""
        if hasattr(self, "_ledfx") and self._ledfx:
            self._ledfx.config["audio"] = self._config
            config_dir = getattr(self._ledfx, "config_dir", None)
            if config_dir and os.path.isdir(config_dir):
                try:
                    save_config(
                        config=self._ledfx.config,
                        config_dir=config_dir,
                    )
                except Exception as e:
                    _LOGGER.warning("Failed to persist audio config: %s", e)

    def _persist_active_device_config(self):
        """Persist active device, upgrading legacy configs without a name."""
        if self._active_device_index is not None:
            self._config["audio_device"] = self._active_device_index
            if not self._config.get("audio_device_name"):
                self._config["audio_device_name"] = (
                    self._active_device_name
                    or self.input_devices().get(self._active_device_index, "")
                )
            self._persist_config()

    def update_config(self, config):
        """Deactivate audio, update config with partial merge, then reactivate."""
        with self.lock:
            incoming = dict(config)
            old_device = self._config.get("audio_device") if hasattr(self, "_config") else None
            old_name = self._config.get("audio_device_name") if hasattr(self, "_config") else None

            # Detect explicit selection
            explicit_device_change = (
                old_device is not None
                and "audio_device" in incoming
                and incoming["audio_device"] != old_device
            )

            # Base config starts with existing config so partial updates (e.g. delay_ms)
            # do not wipe device index or preferred name.
            base = dict(self._config) if hasattr(self, "_config") and self._config else {}

            if explicit_device_change and "audio_device_name" not in incoming:
                base["audio_device_name"] = self.input_devices().get(
                    incoming["audio_device"], ""
                )
                self._preferred_device_missing = False

            config = {**base, **incoming}
            if explicit_device_change and "audio_device_name" not in incoming:
                config["audio_device_name"] = base.get("audio_device_name", "")
            if explicit_device_change:
                self._stalled_devices.pop(config.get("audio_device_name", ""), None)

            new_config = self.AUDIO_CONFIG_SCHEMA.fget()(config)

            device_changing = (
                old_device is not None
                and new_config.get("audio_device") != old_device
            )
            pipeline_keys = ("delay_ms", "sample_rate", "fft_size", "mic_rate")
            pipeline_changing = (
                hasattr(self, "_config")
                and any(self._config.get(k) != new_config.get(k) for k in pipeline_keys)
            )

            if self._is_activated and (device_changing or pipeline_changing):
                self.deactivate()

            self._config = new_config
            self._resolve_device_from_name()
            self._prepare_audio()

            if len(self._callbacks) > self._subscriber_threshold and not self._is_activated:
                self.activate()

            new_device = self._config.get("audio_device")
            if (
                old_device is not None
                and new_device != old_device
                and new_device in self.input_devices()
            ):
                self._ledfx.events.fire_event(
                    AudioDeviceChangeEvent(self.input_devices()[new_device])
                )

            self._persist_config()

    def activate(self):
        """Atomic stream activation with re-entry guard."""
        with AudioInputSource._class_lock:
            if AudioInputSource._activating:
                _LOGGER.warning("activate() re-entry blocked")
                return
            AudioInputSource._activating = True
        try:
            self._activate_inner()
        finally:
            with AudioInputSource._class_lock:
                AudioInputSource._activating = False

    def _activate_inner(self):
        if self._shutting_down or self._is_activated:
            return

        if self._audio is None:
            self._audio = sd

        device_idx = self._config.get("audio_device")
        valid = self.valid_device_indexes()

        if device_idx not in valid:
            device_idx = self.find_best_working_device()
            self._config["audio_device"] = device_idx

        self._prepare_audio()

        # Step 1: Try configured device
        if self.try_open_device(device_idx, reinit=False):
            self._persist_active_device_config()
            self._schedule_watchdog()
            return

        # Step 2: Reinit PortAudio and retry configured device (clears poisoned driver state)
        _LOGGER.info("Reinitializing PortAudio and retrying device [%s]...", device_idx)
        if self.try_open_device(device_idx, reinit=True):
            self._persist_active_device_config()
            self._schedule_watchdog()
            return

        # Step 3: Advance to ranked working devices until one succeeds
        _LOGGER.warning("Configured device [%s] failed. Searching for most working alternative...", device_idx)
        ranked = self.rank_input_devices(prefer_mic=True)
        for cand in ranked:
            if cand == device_idx:
                continue
            if self.try_open_device(cand, reinit=False):
                _LOGGER.info(
                    "Fell back to working audio device [%s]: %s",
                    cand, self._active_device_name,
                )
                self._config["audio_device"] = cand
                self._preferred_device_missing = True
                self._persist_config()
                self._schedule_watchdog()
                return

        self._audio_failures += 1
        _LOGGER.warning("All audio devices failed to open. Will retry in background.")
        self.deactivate()
        self._schedule_watchdog(delay=5.0)

    def try_open_device(self, dev_idx, reinit=False) -> bool:
        if dev_idx is None or dev_idx not in self.valid_device_indexes():
            return False
        if self._stalled_devices:
            name = self.input_devices().get(dev_idx, "")
            if time.monotonic() < self._stalled_devices.get(name, 0):
                return False
            self._stalled_devices.pop(name, None)

        if reinit:
            self._close_stream()
            try:
                sd._terminate()
                sd._initialize()
            except Exception as e:
                _LOGGER.warning("PortAudio reinit failed: %s", e)
                return False

        try:
            self._open_audio_stream(dev_idx)
            self._is_activated = True
            with AudioInputSource._class_lock:
                AudioInputSource._stream = self._stream
                AudioInputSource._audio_stream_active = True
                AudioInputSource._last_active = dev_idx
                AudioInputSource._last_device_name = self._active_device_name
            return True
        except (sd.PortAudioError, OSError, ValueError, IndexError) as err:
            _LOGGER.warning("Audio device [%s] failed to open: %s", dev_idx, err)
            self._close_stream()
            return False

    def _open_audio_stream(self, device_idx):
        devices = self.query_devices()
        hostapis = self.query_hostapis()
        device = devices[device_idx]
        api_name = hostapis[device["hostapi"]]["name"]

        ch = 1
        if api_name == "Windows WASAPI" and "Loopback" in device.get("name", ""):
            ch = min(2, device.get("max_input_channels", 2))

        if api_name == "WEB AUDIO":
            ledfx.api.websocket.ACTIVE_AUDIO_STREAM = self._stream = (
                WebAudioStream(device["client"], self._audio_sample_callback)
            )
        else:
            samplerate_val = int(device.get("default_samplerate", 44100))
            self._stream = self._audio.InputStream(
                samplerate=samplerate_val,
                device=device_idx,
                channels=ch,
                callback=self._audio_sample_callback,
                dtype=np.float32,
                latency="low",
                blocksize=int(samplerate_val / self._config["sample_rate"]),
            )

        self.resampler = samplerate.Resampler("sinc_fastest", channels=1)
        self._stream.start()

        self._last_sample_at = time.monotonic()
        self._active_device_index = device_idx
        dev_name = device.get("name", device.get("client", f"index {device_idx}"))
        self._active_device_name = f"{api_name}: {dev_name}"

        latency = getattr(self._stream, "latency", None)
        self._input_latency_ms = (
            round(float(latency) * 1000, 2) if latency is not None else None
        )
        _LOGGER.info("Audio source opened: %s", self._active_device_name)

    def _close_stream(self):
        stream = self._stream
        self._stream = None
        self._is_activated = False
        self._active_device_index = None
        self._active_device_name = None
        self._input_latency_ms = None

        with AudioInputSource._class_lock:
            AudioInputSource._stream = None
            AudioInputSource._audio_stream_active = False

        if stream is not None:
            for op in (stream.stop, stream.close):
                try:
                    op()
                except (sd.PortAudioError, OSError):
                    _LOGGER.debug("Audio stream could not close cleanly", exc_info=True)

    def deactivate(self):
        with self.lock:
            self._cancel_watchdog()
            self._close_stream()
        _LOGGER.info("Audio source closed.")

    def refresh_devices(self):
        """API compatibility hook for /api/audio/devices/refresh."""
        return self.handle_device_list_change()

    def handle_device_list_change(self):
        """
        Handle system audio device changes (hotplug connect/disconnect).
        Safely stops stream, rescans PortAudio, recovers preferred device by name
        (or selects the best working fallback mic), and reactivates stream.
        """
        with self.lock:
            if self._shutting_down:
                return {"recovered": False, "active": self._is_activated,
                        "device": self._config.get("audio_device")}
            return self._refresh_and_reconnect()

    def _refresh_and_reconnect(self):
        was_active = self._is_activated
        if was_active:
            self._close_stream()
        was_active = self.refresh_device_list() or was_active

        preferred_name = self._config.get("audio_device_name")
        with AudioInputSource._class_lock:
            if not preferred_name:
                preferred_name = AudioInputSource._last_device_name

        found_idx = self.get_device_index_by_name(preferred_name) if preferred_name else -1
        old_idx = self._config.get("audio_device")

        if found_idx != -1:
            _LOGGER.info(
                "Audio device '%s' recovered at index %s (was %s)",
                preferred_name, found_idx, old_idx,
            )
            self._config["audio_device"] = found_idx
            self._preferred_device_missing = False
        else:
            if preferred_name:
                _LOGGER.warning(
                    "Audio device '%s' no longer available. Selecting most working mic.",
                    preferred_name,
                )
                self._preferred_device_missing = True
            fallback_idx = self.find_best_working_device()
            _LOGGER.info("Using fallback device at index %s", fallback_idx)
            self._config["audio_device"] = fallback_idx

        if old_idx != self._config.get("audio_device"):
            self._persist_config()

        if was_active or len(self._callbacks) > self._subscriber_threshold:
            try:
                _LOGGER.info("Reactivating audio stream after device list change...")
                self.activate()
            except Exception as e:
                _LOGGER.error("Failed to reactivate audio stream: %s", e)
                self._schedule_watchdog(delay=5.0)

        if old_idx != self._config.get("audio_device"):
            new_name = self.input_devices().get(self._config.get("audio_device"), "")
            self._ledfx.events.fire_event(AudioDeviceChangeEvent(new_name))

        return {"recovered": True, "active": self._is_activated, "device": self._config.get("audio_device")}

    def _schedule_watchdog(self, delay=2.5):
        if self._shutting_down or self._watchdog_timer is not None:
            return
        if len(self._callbacks) <= self._subscriber_threshold and not self._is_activated:
            return
        self._watchdog_timer = threading.Timer(delay, self._check_audio_health)
        self._watchdog_timer.daemon = True
        self._watchdog_timer.start()

    def _cancel_watchdog(self):
        if self._watchdog_timer is not None:
            self._watchdog_timer.cancel()
            self._watchdog_timer = None

    def _check_audio_health(self):
        """
        Background health watchdog.
        Detects silent / zero-sample stalls (devices that open but deliver no data),
        disconnected streams, and auto-restores preferred devices when reconnected.
        """
        publish_silence = False
        with self.lock:
            self._watchdog_timer = None
            if self._shutting_down or len(self._callbacks) <= self._subscriber_threshold:
                return

            if self._is_activated and self._stream is not None:
                try:
                    healthy = getattr(self._stream, "active", True)
                except (sd.PortAudioError, OSError):
                    healthy = False
                if self._last_sample_at is not None:
                    now = time.monotonic()
                    silence_duration = now - self._last_sample_at
                    if silence_duration > AUDIO_STALL_SECONDS:
                        _LOGGER.warning(
                            "Audio input stream stalled (no frames for %.1fs). Recovering...",
                            silence_duration,
                        )
                        name = self._active_device_name
                        if name and not name.startswith("WEB AUDIO:"):
                            self._stalled_devices[name] = now + AUDIO_STALL_RETRY_SECONDS
                        self._audio_failures += 1
                        healthy = False

                # If on fallback, check if preferred device has returned
                preferred_name = self._config.get("audio_device_name")
                if (preferred_name and self._preferred_device_missing
                        and time.monotonic() >= self._stalled_devices.get(preferred_name, 0)):
                    found = self.get_device_index_by_name(preferred_name)
                    if found != -1 and found != self._active_device_index:
                        _LOGGER.info(
                            "Preferred audio device '%s' has returned! Reconnecting...",
                            preferred_name,
                        )
                        healthy = False

                if not healthy:
                    self._close_stream()

            if not self._is_activated:
                self.handle_device_list_change()
                if not self._is_activated:
                    publish_silence = True

            self._schedule_watchdog()

        if publish_silence and not self._is_activated:
            if hasattr(self, "_raw_audio_sample"):
                self._raw_audio_sample.fill(0)
                self.pre_process_audio()
                self._invalidate_caches()
                self._invoke_callbacks()

    def subscribe(self, callback):
        """Registers a callback with the input source"""
        with self.lock:
            if callback not in self._callbacks:
                self._callbacks.append(callback)
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            if len(self._callbacks) > self._subscriber_threshold:
                if not self._is_activated:
                    self.activate()
                self._schedule_watchdog()

    def unsubscribe(self, callback):
        """Unregisters a callback with the input source"""
        with self.lock:
            if callback in self._callbacks:
                self._callbacks.remove(callback)
            if len(self._callbacks) <= self._subscriber_threshold:
                if self._timer is not None:
                    self._timer.cancel()
                self._timer = threading.Timer(5.0, self.check_and_deactivate)
                self._timer.daemon = True
                self._timer.start()

    def check_and_deactivate(self):
        with self.lock:
            if self._timer is not None:
                self._timer.cancel()
            self._timer = None
            if len(self._callbacks) <= self._subscriber_threshold and self._is_activated:
                self.deactivate()

    def _audio_sample_callback(self, in_data, frame_count, time_info, status):
        """Callback for when a new audio sample is acquired"""
        # Downmix stereo or multi-channel audio to mono
        if isinstance(in_data, np.ndarray):
            raw_sample = np.asarray(in_data, dtype=np.float32)
            if raw_sample.ndim == 2:
                raw_sample = raw_sample.mean(axis=1)
        else:
            raw_sample = np.frombuffer(in_data, dtype=np.float32)

        in_sample_len = len(raw_sample)
        if not in_sample_len:
            return
        out_sample_len = MIC_RATE // self._config["sample_rate"]

        if in_sample_len != out_sample_len:
            processed_audio_sample = self.resampler.process(
                raw_sample,
                out_sample_len / in_sample_len,
            )
        else:
            processed_audio_sample = raw_sample

        if len(processed_audio_sample) != out_sample_len:
            _LOGGER.debug(
                "Discarded malformed audio frame - %s samples, expected %s",
                len(processed_audio_sample),
                out_sample_len,
            )
            return

        self._last_sample_at = time.monotonic()
        self._audio_failures = 0

        # Handle delaying audio with the queue
        if self.delay_queue:
            try:
                self.delay_queue.put_nowait(processed_audio_sample)
            except queue.Full:
                self._raw_audio_sample = self.delay_queue.get_nowait()
                self.delay_queue.put_nowait(processed_audio_sample)
                self.pre_process_audio()
                self._invalidate_caches()
                self._invoke_callbacks()
        else:
            self._raw_audio_sample = processed_audio_sample
            self.pre_process_audio()
            self._invalidate_caches()
            self._invoke_callbacks()

    def _invoke_callbacks(self):
        """Notifies all clients of the new data"""
        for callback in tuple(self._callbacks):
            try:
                callback()
            except Exception as e:
                _LOGGER.error("Audio subscriber callback failed: %s", e)

    def _invalidate_caches(self):
        pass

    def _prepare_audio(self):
        self.pre_emphasis = aubio.digital_filter(3)
        selected_coeff = "matt_mel"
        if hasattr(self, "_ledfx") and self._ledfx and hasattr(self._ledfx, "config"):
            selected_coeff = self._ledfx.config.get("melbanks", {}).get("coeffs_type", "matt_mel")
        if selected_coeff == "matt_mel":
            self.pre_emphasis.set_biquad(0.8268, -1.6536, 0.8268, -1.6536, 0.6536)
        elif selected_coeff == "scott_mel":
            self.pre_emphasis.set_biquad(1.3662, -1.9256, 0.5621, -1.9256, 0.9283)
        else:
            self.pre_emphasis.set_biquad(0.85870, -1.71740, 0.85870, -1.71605, 0.71874)

        freq_domain_length = (self._config["fft_size"] // 2) + 1
        self._raw_audio_sample = np.zeros(
            MIC_RATE // self._config["sample_rate"],
            dtype=np.float32,
        )
        self._phase_vocoder = aubio.pvoc(
            self._config["fft_size"],
            MIC_RATE // self._config["sample_rate"],
        )
        self._frequency_domain_null = aubio.cvec(self._config["fft_size"])
        self._frequency_domain = self._frequency_domain_null
        self._processed_audio_sample = self._raw_audio_sample.copy()
        self._volume = 0.0
        self._volume_filter.value = 0.0
        self._frequency_domain_x = np.linspace(0, MIC_RATE, freq_domain_length)

        samples_to_delay = int(0.001 * self._config["delay_ms"] * self._config["sample_rate"])
        if samples_to_delay:
            self.delay_queue = queue.Queue(maxsize=samples_to_delay)
        else:
            self.delay_queue = None

    def pre_process_audio(self):
        self._raw_audio_sample[np.isnan(self._raw_audio_sample)] = 0
        self._volume = 1 + aubio.db_spl(self._raw_audio_sample) / 100
        self._volume = max(0, min(1, self._volume))
        self._volume_filter.update(self._volume)

        if self._volume_filter.value > self._config["min_volume"]:
            self._processed_audio_sample = self._raw_audio_sample
            if self.pre_emphasis:
                self._processed_audio_sample = self.pre_emphasis(self._raw_audio_sample)
            self._frequency_domain = self._phase_vocoder(self._processed_audio_sample)
        else:
            self._frequency_domain = self._frequency_domain_null

    def audio_sample(self, raw=False):
        if raw:
            return self._raw_audio_sample
        return self._processed_audio_sample

    def frequency_domain(self):
        return self._frequency_domain

    def volume(self, filtered=True):
        if filtered:
            return self._volume_filter.value
        return self._volume


class AudioAnalysisSource(AudioInputSource):
    # https://aubio.org/doc/latest/pitch_8h.html
    PITCH_METHODS = [
        "yinfft",
        "yin",
        "yinfast",
        # mcomb and fcomb appears to just explode something deeep in the aubio code, no logs, no errors, it just dies.
        # "mcomb",
        # "fcomb",
        "schmitt",
        "specacf",
    ]
    # https://aubio.org/doc/latest/specdesc_8h.html
    ONSET_METHODS = [
        "energy",
        "hfc",
        "complex",
        "phase",
        "wphase",
        "specdiff",
        "kl",
        "mkl",
        "specflux",
    ]
    CONFIG_SCHEMA = vol.Schema(
        {
            vol.Optional(
                "pitch_method",
                default="yinfft",
                description="Method to detect pitch",
            ): vol.In(PITCH_METHODS),
            vol.Optional("tempo_method", default="default"): str,
            vol.Optional(
                "onset_method",
                default="hfc",
                description="Method used to detect onsets",
            ): vol.In(ONSET_METHODS),
            vol.Optional(
                "pitch_tolerance",
                default=0.8,
                description="Pitch detection tolerance",
            ): vol.All(vol.Coerce(float), vol.Range(min=0.0, max=2)),
        },
        extra=vol.ALLOW_EXTRA,
    )

    # some frequency constants
    # beat, bass, mids, high
    freq_max_mels = [
        100,
        250,
        3000,
        10000,
    ]

    def __init__(self, ledfx, config):
        config = self.CONFIG_SCHEMA(config)
        super().__init__(ledfx, config)
        self.initialise_analysis()

        # Subscribe functions to be run on every frame of audio
        self.subscribe(self.melbanks)
        self.subscribe(self.pitch)
        self.subscribe(self.onset)
        self.subscribe(self.bar_oscillator)
        self.subscribe(self.volume_beat_now)
        self.subscribe(self.freq_power)

        # ensure any new analysis callbacks are above this line
        self._subscriber_threshold = len(self._callbacks)

    def initialise_analysis(self):
        # melbanks
        if not hasattr(self, "melbanks"):
            self.melbanks = Melbanks(
                self._ledfx, self, self._ledfx.config.get("melbanks", {})
            )

        fft_params = (
            self._config["fft_size"],
            MIC_RATE // self._config["sample_rate"],
            MIC_RATE,
        )

        # pitch, tempo, onset
        self._tempo = aubio.tempo(self._config["tempo_method"], *fft_params)
        self._onset = aubio.onset(self._config["onset_method"], *fft_params)
        self._pitch = aubio.pitch(self._config["pitch_method"], *fft_params)
        self._pitch.set_unit("midi")
        self._pitch.set_tolerance(self._config["pitch_tolerance"])

        # bar oscillator
        self.beat_counter = 0

        # beat oscillator
        self.beat_timestamp = time.time()
        self.beat_period = 2

        # freq power
        self.freq_power_raw = np.zeros(len(self.freq_max_mels))
        self.freq_power_filter = ExpFilter(
            np.zeros(len(self.freq_max_mels)), alpha_decay=0.2, alpha_rise=0.97
        )
        self.freq_mel_indexes = []

        for freq in self.freq_max_mels:
            assert self.melbanks.melbanks_config["max_frequencies"][2] >= freq

            self.freq_mel_indexes.append(
                next(
                    (
                        i
                        for i, f in enumerate(
                            self.melbanks.melbank_processors[
                                2
                            ].melbank_frequencies
                        )
                        if f > freq
                    ),
                    len(
                        self.melbanks.melbank_processors[2].melbank_frequencies
                    ),
                )
            )

        # volume based beat detection
        self.beat_max_mel_index = next(
            (
                i - 1
                for i, f in enumerate(
                    self.melbanks.melbank_processors[0].melbank_frequencies
                )
                if f > self.freq_max_mels[0]
            ),
            self.melbanks.melbank_processors[0].melbank_frequencies[-1],
        )

        self.beat_min_percent_diff = 0.5
        self.beat_min_time_since = 0.1
        self.beat_min_amplitude = 0.5
        self.beat_power_history_len = int(self._config["sample_rate"] * 0.2)

        self.beat_prev_time = time.time()
        self.beat_power_history = deque(maxlen=self.beat_power_history_len)

    def update_config(self, config):
        validated_config = self.CONFIG_SCHEMA(config)
        super().update_config(validated_config)
        self.initialise_analysis()

    def _invalidate_caches(self):
        """Invalidates the cache for all melbank related data"""
        super()._invalidate_caches()

        self.pitch.cache_clear()
        self.onset.cache_clear()
        self.bpm_beat_now.cache_clear()
        self.volume_beat_now.cache_clear()
        self.bar_oscillator.cache_clear()

    @lru_cache(maxsize=None)
    def pitch(self):
        # If our audio handler is returning null, then we just return 0 for midi_value and wait for the device starts sending audio.
        try:
            return self._pitch(self.audio_sample(raw=True))[0]
        except ValueError as e:
            _LOGGER.warning(e)
            return 0

    @lru_cache(maxsize=None)
    def onset(self):
        try:
            return bool(self._onset(self.audio_sample(raw=True))[0])
        except ValueError as e:
            _LOGGER.warning(e)
            return 0

    @lru_cache(maxsize=None)
    def bpm_beat_now(self):
        """
        Returns True if a beat is expected now based on BPM data
        """
        try:
            return bool(self._tempo(self.audio_sample(raw=True))[0])
        except ValueError as e:
            _LOGGER.warning(e)
            return False

    @lru_cache(maxsize=None)
    def volume_beat_now(self):
        """
        Returns True if a beat is expected now based on volume of the beat freq region
        This algorithm is a bit weird, but works quite nicely.
        I've tried my best to optimise it from the original
        implementation in systematic_leds
        """

        time_now = time.time()
        melbank = self.melbanks.melbanks[0][: self.beat_max_mel_index]
        beat_power = np.sum(melbank)
        melbank_max = np.max(melbank)

        # calculates the % difference of the first value of the channel to the average for the channel
        if sum(self.beat_power_history) > 0:
            difference = (
                beat_power
                * self.beat_power_history_len
                / sum(self.beat_power_history)
                - 1
            )
        else:
            difference = 0

        self.beat_power_history.appendleft(beat_power)

        if (
            difference >= self.beat_min_percent_diff
            and melbank_max >= self.beat_min_amplitude
            and time_now - self.beat_prev_time > self.beat_min_time_since
        ):
            self.beat_prev_time = time_now
            return True
        else:
            return False

    def freq_power(self):
        # hard coded this bc i'm tired and it'll run faster

        melbank = self.melbanks.melbanks[2]

        self.freq_power_raw[0] = np.average(
            melbank[: self.freq_mel_indexes[0]]
        )
        self.freq_power_raw[1] = np.average(
            melbank[self.freq_mel_indexes[0] : self.freq_mel_indexes[1]]
        )
        self.freq_power_raw[2] = np.average(
            melbank[self.freq_mel_indexes[1] : self.freq_mel_indexes[2]]
        )
        self.freq_power_raw[3] = np.average(
            melbank[self.freq_mel_indexes[2] : self.freq_mel_indexes[3]]
        )
        np.minimum(self.freq_power_raw, 1, out=self.freq_power_raw)
        self.freq_power_filter.update(self.freq_power_raw)

    def get_freq_power(self, i, filtered=True):
        if filtered:
            value = self.freq_power_filter.value[i]
        else:
            value = self.freq_power_raw[i]

        return value if not np.isnan(value) else 0.0

    def beat_power(self, filtered=True):
        """
        Returns a float (0<=x<=1) corresponding to the beat power
        """
        return self.get_freq_power(0, filtered)

    def bass_power(self, filtered=True):
        """
        Returns a float (0<=x<=1) corresponding to the bass power
        """
        return self.get_freq_power(1, filtered)

    def lows_power(self, filtered=True):
        """
        Returns a float (0<=x<=1) corresponding to the lows power.
        this is just the sum of bass and beat power.
        """
        return (
            self.get_freq_power(0, filtered) + self.get_freq_power(1, filtered)
        ) * 0.5

    def mids_power(self, filtered=True):
        """
        Returns a float (0<=x<=1) corresponding to the mids power
        """
        return self.get_freq_power(2, filtered)

    def high_power(self, filtered=True):
        """
        Returns a float (0<=x<=1) corresponding to the highs power
        """
        return self.get_freq_power(3, filtered)

    @lru_cache(maxsize=None)
    def bar_oscillator(self):
        """
        Returns a float (0<=x<4) corresponding to the position of the beat
        tracker in the musical bar (4 beats)
        This is synced and quantized to the bpm of whatever is playing.
        While the beat number might not necessarily be accurate, the
        relative position of the tracker between beats will be quite accurate.

        NOTE: currently this makes no attempt to guess which beat is the first
        in the bar. It simple counts to four with each beat that is detected.
        The actual value of the current beat in the bar is completely arbitrary,
        but in time with each beat.

        0           1           2           3
        {----------time for one bar---------}
               ^    -->      -->      -->
            value of
        beat grid pointer
        """
        # update tempo and oscillator
        # print(self._tempo.get_delay_s())
        if self.bpm_beat_now():
            self.beat_counter = (self.beat_counter + 1) % 4
            self.beat_period = self._tempo.get_period_s()
            # print("beat at:", self._tempo.get_delay_s())
            self.beat_timestamp = time.time()
            oscillator = self.beat_counter
        else:
            time_since_beat = time.time() - self.beat_timestamp
            oscillator = (
                1 - (self.beat_period - time_since_beat) / self.beat_period
            ) + self.beat_counter
            # ensure it's between 0 and 1. useful when audio cuts
            oscillator = min(4, oscillator)
            oscillator = max(0, oscillator)
        return oscillator

    def beat_oscillator(self):
        """
        returns a float (0<=x<1) corresponding to the relative position of the
        bar oscillator in the current beat.

        0                0.5                 <1
        {----------time for one beat---------}
               ^    -->      -->      -->
            value of
           oscillator
        """
        return self.bar_oscillator() % 1


@Effect.no_registration
class AudioReactiveEffect(Effect):
    """
    Base for audio reactive effects. This really just subscribes
    to the melbank input source and forwards input along to the
    subclasses. This can be expanded to do the common r/g/b filters.
    """

    # this can be used by inheriting classes for power func selection in schema
    # see magnitude or scan effect for examples
    POWER_FUNCS_MAPPING = {
        "Beat": "beat_power",
        "Bass": "bass_power",
        "Lows (beat+bass)": "lows_power",
        "Mids": "mids_power",
        "High": "high_power",
    }

    def __init__(self, ledfx, config):
        super().__init__(ledfx, config)
        # protect against possible deactivate race condition
        self.audio = None

    def activate(self, channel):
        _LOGGER.info("Activating AudioReactiveEffect.")
        super().activate(channel)

        if not self._ledfx.audio or id(AudioAnalysisSource) != id(
            self._ledfx.audio.__class__
        ):
            self._ledfx.audio = AudioAnalysisSource(
                self._ledfx, self._ledfx.config.get("audio", {})
            )

        self.audio = self._ledfx.audio
        self._ledfx.audio.subscribe(self._audio_data_updated)

    def deactivate(self):
        _LOGGER.info("Deactivating AudioReactiveEffect.")
        if self.audio:
            self.audio.unsubscribe(self._audio_data_updated)
        super().deactivate()

    def create_filter(self, alpha_decay, alpha_rise):
        # TODO: Since most effects reuse the same general filters it would be
        # nice for all that computation to be shared. This mean that shared
        # filters are needed, or if there is really just a small set of filters
        # that those get added to the Melbank input source instead.
        return ExpFilter(alpha_decay=alpha_decay, alpha_rise=alpha_rise)

    def _audio_data_updated(self):
        self.melbank.cache_clear()
        with self.lock:
            if self.is_active:
                self.audio_data_updated(self.audio)

    def audio_data_updated(self, data):
        """
        Callback for when the audio data is updated. Should
        be implemented by subclasses
        """
        pass

    def clear_melbank_freq_props(self):
        """
        Clears the cached data for selecting and interpolating melbank.
        Almost all the properties used to build the melbank are cached
        to try and ease computational load.
        """

        for prop in [
            "_selected_melbank",
            "_melbank_min_idx",
            "_melbank_max_idx",
            "_input_mel_length",
        ]:
            if hasattr(self, prop):
                delattr(self, prop)

        self._melbank_interp_linspaces.cache_clear()

    @cached_property
    def _selected_melbank(self):
        return next(
            (
                i
                for i, x in enumerate(
                    self.audio.melbanks.melbanks_config["max_frequencies"]
                )
                if x >= self._virtual.frequency_range.max
            ),
            len(self.audio.melbanks.melbanks_config["max_frequencies"]),
        )

    @cached_property
    def _melbank_min_idx(self):
        return next(
            idx
            for idx, freq in enumerate(
                self.audio.melbanks.melbank_processors[
                    self._selected_melbank
                ].melbank_frequencies
            )
            if freq >= self._virtual.frequency_range.min
        )

    @cached_property
    def _melbank_max_idx(self):
        return next(
            (
                idx
                for idx, freq in enumerate(
                    self.audio.melbanks.melbank_processors[
                        self._selected_melbank
                    ].melbank_frequencies
                )
                if freq >= self._virtual.frequency_range.max
            ),
            len(
                self.audio.melbanks.melbank_processors[
                    self._selected_melbank
                ].melbank_frequencies
            ),
        )

    @cached_property
    def _input_mel_length(self):
        return self._melbank_max_idx - self._melbank_min_idx

    @lru_cache(maxsize=16)
    def _melbank_interp_linspaces(self, size):
        old = np.linspace(0, 1, self._input_mel_length)
        new = np.linspace(0, 1, size)
        return (new, old)

    def melbank_no_nan(self, melbank):
        # Check for NaN values in the melbank array, replace with 0 in place
        # Difficult to determine why this happens, but it seems to be related to
        # the audio input device.
        # TODO: Investigate why NaNs are present in the melbank array for some people/devices
        if np.isnan(melbank).any():
            _LOGGER.warning(
                "NaN values detected in the melbank array and replaced with 0."
            )
            # Replace NaN values with 0
            np.nan_to_num(melbank, copy=False)

    @lru_cache(maxsize=None)
    def melbank(self, filtered=False, size=0):
        """
        This little bit of code pulls together information from the effect's
        virtual (which controls the audio frequency range), and uses that
        to deliver the melbank, correctly selected and interpolated, to the effect

        size, int      : interpolate the melbank to the target size. value of 0 is no interpolation
        filtered, bool : melbank with smoothed attack and decay
        """
        if filtered:
            melbank = self.audio.melbanks.melbanks_filtered[
                self._selected_melbank
            ][self._melbank_min_idx : self._melbank_max_idx]
        else:
            melbank = self.audio.melbanks.melbanks[self._selected_melbank][
                self._melbank_min_idx : self._melbank_max_idx
            ]

        self.melbank_no_nan(melbank)

        if size and (self._input_mel_length != size):
            return np.interp(*self._melbank_interp_linspaces(size), melbank)
        else:
            return melbank

    def melbank_thirds(self, **kwargs):
        """
        Returns the melbank split into three sections (unequal length)
        Useful for effects that use lows, mids, and highs
        """
        melbank = self.melbank(**kwargs)
        mel_length = len(melbank)
        splits = tuple(map(lambda i: int(i * mel_length), [0.2, 0.5]))

        return np.split(melbank, splits)
