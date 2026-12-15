"""Regression checks for connection loss, identity-safe recovery and phase preservation."""
import asyncio
from datetime import datetime, timezone
import json
import logging.handlers
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from scripts import windows_startup as startup
from ledfx.controller_health import controller_health
from ledfx.api.device import DeviceEndpoint


def main():
    settings={"day_effects":{"tree":{"type":"astra"}},"health_targets":{
        "tree":{"host":"tree.local","fallback_ip":"192.0.2.4","mac":"aabbccddeeff","virtual_id":"tree"}}}
    virtuals={"paused":False,"virtuals":{"tree":{"active":True,"effect":{"type":"astra"}}}}
    info={"mac":"aabbccddeeff","live":True,"ip":"192.0.2.4","uptime":100,
          "wifi":{"rssi":-60},"leds":{"fps":25},"freeheap":19000}
    state={}
    # A restarted worker can use the current transport IP without old DNS or
    # static fallback addresses, while still verifying the controller identity.
    configured = {"tree": {"poll": -1000, "recover": -1000, "configured_ip": "192.0.2.9"}}
    with patch.object(startup,"api") as api, \
         patch.object(startup,"wled_info",return_value=dict(info,ip="192.0.2.9")) as probe:
        assert startup.check_health(settings,True,virtuals,configured,now=0)
        probe.assert_called_once_with("192.0.2.9")
        api.assert_not_called()

    with patch.object(startup,"api",return_value={}) as api, \
         patch.object(startup,"wled_info",return_value=info) as probe:
        assert startup.can_adopt_output(settings,True,virtuals)
        night={"virtuals":{"tree":{"active":True,"effect":startup.BLACK}}}
        assert not startup.can_adopt_output(settings,True,night)
        assert startup.can_adopt_output(settings,False,night)
        assert startup.check_health(settings,True,virtuals,state,now=0)
        api.assert_not_called()
        probe.side_effect=OSError("Wi-Fi unreachable")
        assert not startup.check_health(settings,True,virtuals,state,now=30)
        assert state["tree"]["outage_count"]==1
        assert "192.0.2.4: Wi-Fi unreachable" in state["tree"]["error"]
        assert "tree.local: Wi-Fi unreachable" in state["tree"]["error"]
        count=probe.call_count
        assert not startup.check_health(settings,True,virtuals,state,now=35)
        assert probe.call_count==count
        assert not startup.check_health(settings,True,virtuals,state,now=40)
        assert state["tree"]["consecutive_failures"]==2
        probe.side_effect=None
        info["uptime"]=160
        assert startup.check_health(settings,True,virtuals,state,now=50)
        assert state["tree"]["last_outage_seconds"]==20
        assert state["tree"]["wifi_rssi"]==-60
        assert "warning" not in state["tree"]
        api.assert_not_called()  # A spontaneous return needs no animation reset.
        info["live"]=False
        assert startup.check_health(settings,True,virtuals,state,now=80)
        assert any(c.args[1:3]==("/api/devices/tree","POST") for c in api.call_args_list)
        assert not any("/effects" in c.args[1] for c in api.call_args_list)
        api.reset_mock()
        # An old DHCP lease may now belong to someone else. No mutation before
        # the hostname candidate matches the intended controller's full MAC.
        info.update(ip="192.0.2.9",live=True,uptime=20)
        probe.side_effect=[dict(info,mac="112233445566"),info]
        assert startup.check_health(settings,True,virtuals,state,now=110)
        assert state["tree"]["ip"]=="192.0.2.9"
        assert state["tree"]["observed_reboots"]==1
        assert state["tree"]["address_refresh_pending"]
        api.assert_not_called()  # Address move during the recovery cooldown is retained.
        probe.side_effect=None
        assert startup.check_health(settings,True,virtuals,state,now=140)
        assert any(c.args[1:3]==("/api/devices/tree","POST") for c in api.call_args_list)
        assert "address_refresh_pending" not in state["tree"]
        assert not any("/effects" in c.args[1] for c in api.call_args_list)
        api.side_effect=RuntimeError("Local API unavailable")
        info["live"]=False
        assert not startup.check_health(settings,True,virtuals,state,now=200)
        assert state["tree"]["online"]  # Local recovery errors are not Wi-Fi failures.
        assert state["tree"]["outage_count"]==1
        api.side_effect=None
        info["live"]=True
        assert startup.check_health(settings,True,virtuals,state,now=230)
        assert "recovery_error" not in state["tree"]

    with TemporaryDirectory(prefix="erdtree-health-") as directory:
        stamp=datetime.now(timezone.utc).isoformat()
        now=datetime.fromisoformat(stamp).timestamp()
        path=Path(directory)/"windows-controller-status.json"
        receipt={"updated":stamp,"hardware":{"tree":dict(state["tree"],checked=stamp)}}
        path.write_text(json.dumps(receipt))
        assert controller_health(directory,"tree",now)["reachable"]
        assert controller_health(directory,"tree",now+91) is None
        receipt["hardware"]["tree"].update(online=False,live=False,error="Wi-Fi unreachable")
        path.write_text(json.dumps(receipt))
        assert not controller_health(directory,"tree",now)["reachable"]
        path.write_text("partial write")
        assert controller_health(directory,"tree",now) is None

    device=SimpleNamespace(type="wled",resolve_address=AsyncMock(),is_active=lambda:True,
        subdevice=SimpleNamespace(is_active=lambda:True,connection_warning=False),activate=Mock())
    endpoint=SimpleNamespace(_ledfx=SimpleNamespace(devices=SimpleNamespace(get=lambda _:device),
        virtuals=SimpleNamespace(_paused=False,values=lambda:[])),bare_request_success=AsyncMock())
    asyncio.run(DeviceEndpoint.post(endpoint,"tree",None))
    device.resolve_address.assert_awaited_once()
    device.activate.assert_not_called()  # Never zero the frame buffer on a healthy reconnect.
    device.subdevice.connection_warning=True
    asyncio.run(DeviceEndpoint.post(endpoint,"tree",None))
    device.activate.assert_called_once()
    print("PASS: outage/recovery history, faster bounded retry, MAC-safe address changes, preserved effect/framebuffer, daytime adoption, fresh/stale/offline status")


if __name__=="__main__":main()
