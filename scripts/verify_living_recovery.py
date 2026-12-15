"""Regression checks for the actual file-lock, DNS and RDP failure modes in logs."""
import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from scripts import windows_startup as startup
from ledfx.api.audio_devices import AudioDevicesEndpoint
from ledfx.effects.audio import AudioInputSource


def main():
    with patch.object(startup.psutil,"wait_procs",return_value=([],[Mock()])):
        try:
            startup.wait_for_ledfx_exit([Mock()],timeout=1)
            raise AssertionError("Still-saving process accepted as fully stopped")
        except RuntimeError:
            pass
    with patch.object(startup.psutil,"wait_procs",return_value=([Mock()],[])):
        startup.wait_for_ledfx_exit([Mock()],timeout=1)
    with TemporaryDirectory(prefix="erdtree-status-") as directory, patch.object(startup,"CONFIG_DIR",Path(directory)):
        original=Path.replace
        attempts=[]
        def replace(path,target):
            attempts.append(1)
            if len(attempts)<3:
                raise PermissionError("simulated Windows reader lock")
            return original(path,target)
        with patch.object(Path,"replace",replace),patch.object(startup.time,"sleep"):
            assert startup.write_status("test.json",state="running")
            assert len(attempts)==3
            assert json.loads((Path(directory)/"test.json").read_text())["state"]=="running"
        with patch.object(Path,"replace",side_effect=PermissionError("persistent reader")),patch.object(startup.time,"sleep"):
            assert not startup.write_status("test.json",state="still controlling")
            assert json.loads((Path(directory)/"test.json").read_text())["state"]=="running"

    settings={"day_effects":{"tree":{"type":"chromance_effect_erdtree_astra"}},
              "health_targets":{"tree":{"host":"tree.local","fallback_ip":"192.0.2.4",
                                         "mac":"aabbccddeeff","virtual_id":"tree"}}}
    virtuals={"virtuals":{"tree":{"active":True,"effect":{"type":"chromance_effect_erdtree_astra"}}}}
    info={"mac":"aabbccddeeff","live":True,"ip":"192.0.2.4"}
    with patch.object(startup,"wled_info",return_value=info) as read, \
         patch.object(startup,"api") as api:
        state={}
        assert startup.check_health(settings,True,virtuals,state,now=0)
        assert read.call_args_list[0].args==("192.0.2.4",)
        assert read.call_count==1  # Verified IP avoids unnecessary hostname resolution.
        api.assert_not_called()  # Healthy output is preserved even when name lookup fails.
        assert state["tree"]["live"]

    telemetry={"input_available":False,"input_open_failures":20}
    def api(settings,path,method="GET",body=None):
        if path.endswith("telemetry"):return telemetry
        if path=="/api/config":return {"audio":{"audio_device_name":"MME: Remote Audio"}}
        if path=="/api/audio/devices/refresh":return {"refreshed":True}
        return {"status":"success"}
    with patch.object(startup,"api",side_effect=api) as requests, \
         patch.object(startup,"probe_microphone",return_value=False) as probe:
        state={}
        assert not startup.check_audio_recovery(settings,True,virtuals,state,now=0)
        probe.assert_called_once()
        assert not any(c.args[1]=="/api/power" for c in requests.call_args_list)
        probe.return_value=True
        assert not startup.check_audio_recovery(settings,True,virtuals,state,now=60)
        assert startup.check_audio_recovery(settings,True,virtuals,state,now=121)
        assert requests.call_args_list[-1].args[1:]==("/api/audio/devices/refresh","POST")
        assert not any(c.args[1]=="/api/power" for c in requests.call_args_list)
        assert not startup.check_audio_recovery(settings,True,virtuals,state,now=300)
        assert not startup.check_audio_recovery(settings,False,virtuals,state,now=900)

    # Sample playback must restore a saved microphone even while RDP removed it.
    config={"audio":{"prefer_default_input":True}}
    endpoint=SimpleNamespace(_ledfx=SimpleNamespace(config=config,config_dir="unused",
                                                   audio=SimpleNamespace(update_config=Mock())),
                             request_success=AsyncMock(return_value="ok"))
    request=SimpleNamespace(json=AsyncMock(return_value={"name":"MME: Remote Audio"}))
    with patch.object(AudioInputSource,"input_devices",return_value={}), \
         patch.object(AudioInputSource,"valid_device_indexes",return_value=()), \
         patch("ledfx.api.audio_devices.save_config"):
        assert asyncio.run(AudioDevicesEndpoint.put(endpoint,request))=="ok"
        assert config["audio"]["audio_device_name"]=="MME: Remote Audio"
        assert config["audio"]["audio_device"] is None
    print("PASS: shutdown-save completion, transient/persistent file locks, verified DNS fallback, bounded RDP probe recovery, missing input preference restoration")


if __name__=="__main__":main()
