"""Explicit recovery of an unavailable Windows input without effect reactivation."""
import asyncio
from ledfx.api import RestEndpoint
from ledfx.effects.audio import AudioInputSource


class AudioDevicesRefreshEndpoint(RestEndpoint):
    ENDPOINT_PATH = "/api/audio/devices/refresh"

    async def post(self):
        if self._ledfx.audio is not None:
            result = await asyncio.get_running_loop().run_in_executor(
                None, self._ledfx.audio.handle_device_list_change
            )
        else:
            result = await asyncio.get_running_loop().run_in_executor(
                None, AudioInputSource.refresh_device_list
            )
        return await self.bare_request_success({"refreshed": True, "result": result})
