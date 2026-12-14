"""Small numerical diagnostics for Astra; no audio samples are returned or stored."""
from time import monotonic, perf_counter
import numpy as np
from ledfx.api import RestEndpoint
from ledfx.controller_health import controller_health
from ledfx.effects.audio import AUDIO_STALL_SECONDS


class VirtualTelemetryEndpoint(RestEndpoint):
    ENDPOINT_PATH = "/api/virtuals/{virtual_id}/telemetry"

    async def get(self, virtual_id):
        virtual = self._ledfx.virtuals.get(virtual_id)
        if virtual is None:
            return await self.invalid_request("Virtual not found")
        effect = virtual.active_effect
        if effect is None or effect.type != "chromance_effect_erdtree_astra":
            return await self.invalid_request("Astra is not active on this virtual")
        with effect.lock:
            age = perf_counter()-effect._sample[0]
            levels = effect._envelope.tolist()
            source = effect.audio
            last_sample = source._last_sample_at if source else None
            callback_age = monotonic() - last_sample if last_sample is not None else None
            result = {
                "effect": effect.name,
                "input_rms": round(getattr(effect, "_input_rms", 0), 8),
                "mean_brightness": round(float(effect.pixels.mean()), 3),
                "clipped_channels": round(float((effect.pixels >= 250).mean()), 4),
                "audio_age_seconds": round(age, 3) if age < 1e6 else None,
                "level": round(levels[0], 4),
                "bass": round(levels[1], 4),
                "mids": round(levels[2], 4),
                "highs": round(levels[3], 4),
                "peak_amplitude": round(effect._peak, 5),
                "active_waves": len(effect._notes) if effect.config["living_tree"] else len(effect._pulses),
                "active_notes": len(effect._notes),
                "notes_by_band": dict(zip(("bass", "mids", "treble"),effect._note_counts.tolist())),
                "note_origins": {band: {
                    "min_height": round(min(heights),3), "max_height": round(max(heights),3)
                } for band,heights in zip(("bass","mids","treble"),effect._note_origin_heights) if heights},
                "note_queue_ms_p95": round(float(np.percentile(effect._note_queue_delays,95)),2)
                    if effect._note_queue_delays else None,
                "active_streaks": len(effect._wanderers),
                "last_burst_age_seconds": round(effect._age-effect._last_pulse, 3)
                    if effect._last_pulse > -1e8 else None,
                "render_ms": round(getattr(effect, "_render_ms", 0), 3),
                "effect_age_seconds": round(effect._age, 3),
                "rendered_frames": effect._render_count,
                "calm_speech": effect.config["calm_speech"],
                "music_mode": effect.config["music_mode"],
                "living_tree": effect.config["living_tree"],
                "ambient_flow_active": bool(effect.config["living_tree"] and effect.config["ambient_flow"] > 0),
                "musical_events": effect._event_count,
                "input_available": bool(source and source._is_activated
                                        and callback_age is not None and callback_age <= AUDIO_STALL_SECONDS),
                "input_open_failures": getattr(effect.audio, "_audio_failures", 0),
                "input_device_name": getattr(effect.audio,"_active_device_name",None),
                "reported_input_latency_ms": getattr(effect.audio,"_input_latency_ms",None),
                "input_callback_age_seconds": round(callback_age, 3) if callback_age is not None else None,
            }
            intervals = list(effect._frame_intervals)
        device = self._ledfx.devices.get(virtual.id)
        result["controller_health"] = controller_health(getattr(self._ledfx,"config_dir",None),virtual.id)
        transport = getattr(device, "subdevice", device)
        if transport is not None and hasattr(transport, "frame_intervals"):
            intervals = list(transport.frame_intervals)
            result["sent_frames"] = transport.sent_frames
        if intervals:
            intervals = np.asarray(intervals)*1000
            result["frame_delivery"] = {
                "fps": round(1000/float(intervals.mean()), 2),
                "interval_ms_p50": round(float(np.median(intervals)), 2),
                "interval_ms_p95": round(float(np.percentile(intervals, 95)), 2),
                "interval_ms_max": round(float(intervals.max()), 2),
                "gaps_over_100ms": int((intervals > 100).sum()),
                "samples": len(intervals),
            }
        return await self.bare_request_success(result)
