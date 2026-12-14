import logging
from typing import Callable

import numpy as np

_LOGGER = logging.getLogger(__name__)


class Event:
    """Base for events"""

    BASE_CONFIG_UPDATE = "base_config_update"
    LEDFX_SHUTDOWN = "shutdown"
    DEVICE_CREATED = "device_created"
    DEVICE_UPDATE = "device_update"
    DEVICES_UPDATED = "devices_updated"
    VIRTUAL_UPDATE = "virtual_update"
    VISUALISATION_UPDATE = "visualisation_update"
    GRAPH_UPDATE = "graph_update"
    EFFECT_SET = "effect_set"
    EFFECT_CLEARED = "effect_cleared"
    SCENE_ACTIVATED = "scene_activated"
    SCENE_DELETED = "scene_deleted"
    PRESET_ACTIVATED = "preset_activated"
    VIRTUAL_CONFIG_UPDATE = "virtual_config_update"
    GLOBAL_PAUSE = "global_pause"
    VIRTUAL_PAUSE = "virtual_pause"
    AUDIO_INPUT_DEVICE_CHANGED = "audio_input_device_changed"
    AUDIO_DEVICE_LIST_CHANGED = "audio_device_list_changed"
    AUDIO_SOURCE_ERROR = "audio_source_error"

    def __init__(self, type: str):
        self.event_type = type

    def to_dict(self):
        return self.__dict__


class DeviceUpdateEvent(Event):
    """Event emitted when a device's pixels are updated"""

    def __init__(self, device_id: str, pixels: np.ndarray):
        super().__init__(Event.DEVICE_UPDATE)
        self.device_id = device_id
        # self.pixels = pixels.astype(np.uint8).T.tolist()
        self.pixels = pixels


class DeviceCreatedEvent(Event):
    """Event emitted when a device is created"""

    def __init__(self, device_name):
        self.device_name = device_name
        super().__init__(Event.DEVICE_CREATED)


class DevicesUpdatedEvent(Event):
    """
    Event emitted when a device changes status due to something outside the users control - this is used to update the frontend
    """

    def __init__(self, device_id: str):
        super().__init__(Event.DEVICES_UPDATED)
        self.device_id = device_id


class VirtualUpdateEvent(Event):
    """Event emitted when a virtual's pixels are updated"""

    def __init__(self, virtual_id: str, pixels: np.ndarray):
        super().__init__(Event.VIRTUAL_UPDATE)
        self.virtual_id = virtual_id
        self.pixels = pixels


class GlobalPauseEvent(Event):
    """Event emitted when all virtuals are paused"""

    def __init__(self):
        super().__init__(Event.GLOBAL_PAUSE)


class VirtualPauseEvent(Event):
    """Event emitted when virtual updated paused"""

    def __init__(self, virtual_id: str):
        super().__init__(Event.VIRTUAL_PAUSE)
        self.virtual_id = virtual_id


class AudioDeviceChangeEvent(Event):
    """Event emitted when the audio capture device is changed"""

    def __init__(self, audio_input_device_name: str):
        super().__init__(Event.AUDIO_INPUT_DEVICE_CHANGED)
        self.audio_input_device_name = audio_input_device_name


class GraphUpdateEvent(Event):
    """Event emitted when an audio graph is updated"""

    def __init__(
        self,
        graph_id: str,
        melbank: np.ndarray,
        frequencies: np.ndarray,
    ):
        super().__init__(Event.GRAPH_UPDATE)
        self.graph_id = graph_id
        self.melbank = melbank.tolist()
        self.frequencies = frequencies.tolist()


class VisualisationUpdateEvent(Event):
    """Event that encompasses DeviceUpdateEvent and VirtualUpdateEvent
    used to send pixel data to frontend at a constant rate"""

    def __init__(
        self,
        is_device: bool,  # true if device, false if virtual
        vis_id: str,  # id of device/virtual
        pixels: np.ndarray,
    ):
        super().__init__(Event.VISUALISATION_UPDATE)
        self.is_device = is_device
        self.vis_id = vis_id
        self.pixels = pixels


class EffectSetEvent(Event):
    """Event emitted when an effect is set or updated"""

    def __init__(self, effect_name, effect_id, effect_config, virtual_id):
        super().__init__(Event.EFFECT_SET)
        self.effect_name = effect_name
        self.effect_id = effect_id
        self.effect_config = effect_config
        self.virtual_id = virtual_id


class EffectClearedEvent(Event):
    """Event emitted when an effect is cleared"""

    def __init__(self):
        super().__init__(Event.EFFECT_CLEARED)


class SceneActivatedEvent(Event):
    """Event emitted when a scene is set"""

    def __init__(self, scene_id):
        super().__init__(Event.SCENE_ACTIVATED)
        self.scene_id = scene_id


class SceneDeletedEvent(Event):
    """Event emitted when a scene is set"""

    def __init__(self, scene_id):
        super().__init__(Event.SCENE_DELETED)
        self.scene_id = scene_id


class VirtualConfigUpdateEvent(Event):
    """Event emitted when a virtual is updated, including effect changes"""

    def __init__(self, virtual_id, config):
        super().__init__(Event.VIRTUAL_CONFIG_UPDATE)
        self.virtual_id = virtual_id
        self.config = config


class BaseConfigUpdateEvent(Event):
    """
    Event emitted when an item in the base configuration is updated.
    """

    def __init__(self, config):
        super().__init__(Event.BASE_CONFIG_UPDATE)
        self.config = config


class LedFxShutdownEvent(Event):
    """Event emitted when LedFx is shutting down"""

    def __init__(self):
        super().__init__(Event.LEDFX_SHUTDOWN)


class AudioDeviceListChangedEvent(Event):
    """Event emitted when the system audio device list changes (devices added/removed)"""

    def __init__(self):
        super().__init__(Event.AUDIO_DEVICE_LIST_CHANGED)


class AudioSourceErrorEvent(Event):
    """Event emitted when the configured audio source cannot be opened."""

    def __init__(self, error_type: str, message: str, device_name: str = ""):
        super().__init__(Event.AUDIO_SOURCE_ERROR)
        self.error_type = error_type
        self.message = message
        self.device_name = device_name


class EventListener:
    def __init__(self, callback: Callable, event_filter: dict = {}):
        self.callback = callback
        self.filter = event_filter if event_filter is not None else {}
        self.active = True

    def filter_event(self, event):
        event_dict = event.to_dict()
        for filter_key in self.filter:
            if event_dict.get(filter_key) != self.filter[filter_key]:
                return True

        return False

    def revoke(self) -> None:
        self.active = False


class Events:
    def __init__(self, ledfx):
        self._ledfx = ledfx
        import threading
        self._lock = threading.Lock()
        self._listeners: dict[str, tuple[EventListener, ...]] = {}
        self._listener_errors: dict[tuple[str, str], tuple[float, int]] = {}

    def has_listeners(self, event_type: str) -> bool:
        with self._lock:
            return bool(self._listeners.get(event_type))

    def fire_event(self, event: Event) -> None:
        with self._lock:
            listeners = self._listeners.get(event.event_type, ())

        for listener in listeners:
            try:
                filtered = listener.filter_event(event)
            except Exception as error:
                self._report_error(event.event_type, listener, error)
                continue
            if not filtered:
                self._ledfx.loop.call_soon_threadsafe(self._invoke, listener, event)

    def _invoke(self, listener: EventListener, event: Event) -> None:
        if not listener.active:
            return
        try:
            listener.callback(event)
        except Exception as error:
            self._report_error(event.event_type, listener, error)

    def _report_error(self, event_type: str, listener: EventListener, exc: Exception) -> None:
        import time
        name = getattr(listener.callback, "__qualname__", repr(listener.callback))
        category = (name, type(exc).__name__)
        now = time.monotonic()
        with self._lock:
            last_report, count = self._listener_errors.get(category, (None, 0))
            count += 1
            if last_report is not None and now - last_report < 1.0:
                self._listener_errors[category] = (last_report, count)
                return
            self._listener_errors[category] = (now, 0)
        _LOGGER.error(
            "Event listener %s failed on %s (%d errors since last report)",
            name,
            event_type,
            count,
            exc_info=exc,
        )

    def add_listener(
        self,
        callback: Callable,
        event_type: str,
        event_filter: dict = {},
    ) -> Callable[[], None]:
        listener = EventListener(callback, event_filter)
        with self._lock:
            self._listeners[event_type] = self._listeners.get(event_type, ()) + (listener,)

        def remove_listener() -> None:
            listener.revoke()
            self._remove_listener(event_type, listener)

        return remove_listener

    def _remove_listener(self, event_type: str, listener: EventListener) -> None:
        with self._lock:
            current = self._listeners.get(event_type, ())
            new_listeners = tuple(l for l in current if l is not listener)
            if new_listeners:
                self._listeners[event_type] = new_listeners
            else:
                self._listeners.pop(event_type, None)


# def get_event_types():
#     """Get a list of the types of events available"""
#     return [event for event in vars(Event) if (not event.startswith('__')) and (event.isupper())]

# print(get_event_types())
