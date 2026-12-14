import logging
from json import JSONDecodeError

from aiohttp import web

from ledfx.api import RestEndpoint
from ledfx.config import save_config
from ledfx.effects.audio import AudioInputSource

_LOGGER = logging.getLogger(__name__)

""" Work In Progress """


class AudioDevicesEndpoint(RestEndpoint):
    ENDPOINT_PATH = "/api/audio/devices"

    _audio = None

    async def get(self) -> web.Response:
        """
        Get list of audio devices using sound device

        Returns:
            web.Response: The response containing the list of audio devices and the active device index.
        """
        audio_config = AudioInputSource.AUDIO_CONFIG_SCHEMA.fget()(
            self._ledfx.config.get("audio", {})
        )

        response = {}
        response["active_device_index"] = audio_config.get("audio_device")
        response["active_device_name"] = audio_config.get("audio_device_name", "")
        response["devices"] = (
            AudioInputSource.input_devices()
        )  # dict(enumerate(input_devices))
        return await self.bare_request_success(response)

    async def put(self, request: web.Request) -> web.Response:
        """
        Set audio device to use as input.

        Args:
            request (web.Request): The request object containing the new device `index`.

        Returns:
            web.Response: The HTTP response object.

        """
        try:
            data = await request.json()
        except JSONDecodeError:
            return await self.json_decode_error()

        index = data.get("index")
        if index is None:
            index = data.get("audio_device")
        requested_name = data.get("name") or data.get("audio_device_name")
        devices = AudioInputSource.input_devices()
        if index is None and not isinstance(requested_name, str):
            return await self.invalid_request(
                "Provide an input device index or its saved name"
            )
        if index is None:
            if not requested_name.strip():
                return await self.invalid_request("Audio input name cannot be empty")
            index = next((i for i, name in devices.items() if name == requested_name), None)

        valid_indexes = AudioInputSource.valid_device_indexes()

        if index is not None and index not in valid_indexes:
            return await self.invalid_request(
                f"Invalid device index [{index}]"
            )

        # Update and save config
        new_config = dict(self._ledfx.config.get("audio", {}))
        new_config["audio_device"] = int(index) if index is not None else None
        new_config["audio_device_name"] = devices[index] if index is not None else requested_name
        self._ledfx.config["audio"] = new_config

        save_config(
            config=self._ledfx.config,
            config_dir=self._ledfx.config_dir,
        )

        if self._ledfx.audio:
            self._ledfx.audio.update_config(new_config)

        return await self.request_success()
