"""Bounded live continuity/transport check; stores numerical telemetry only."""
import json
from pathlib import Path
import time
from urllib.request import Request, urlopen

ROOT=Path(__file__).resolve().parents[1]
BASE="http://127.0.0.1:1234"
TREE="wled-d9d5ab"


def request(url,method="GET"):
    with urlopen(Request(url,method=method),timeout=5) as response:
        data=json.load(response)
    if data.get("status")=="failed":raise RuntimeError(str(data))
    return data


def main():
    start=request(BASE+f"/api/virtuals/{TREE}/telemetry")
    # An already-open microphone must not be disrupted by a catalog refresh.
    refresh=request(BASE+"/api/audio/devices/refresh","POST")
    if start["input_available"]:assert not refresh["refreshed"],refresh
    rows=[]
    previous=start
    for _ in range(6):
        time.sleep(5)
        telemetry=request(BASE+f"/api/virtuals/{TREE}/telemetry")
        info=request("http://192.168.4.31/json/info")
        assert info["mac"]=="4cebd6d9d5ab" and info["live"]
        assert telemetry["effect_age_seconds"]>previous["effect_age_seconds"]
        assert telemetry["rendered_frames"]>previous["rendered_frames"]
        assert telemetry["frame_delivery"]["gaps_over_100ms"]==0,telemetry
        rows.append(dict(telemetry=telemetry,wled_fps=info["leds"]["fps"]))
        previous=telemetry
    config=request(BASE+"/api/devices/"+TREE)
    with urlopen("http://192.168.4.31/cfg.json",timeout=5) as response:
        hardware=json.load(response)
    result=dict(refresh_result=refresh,configured_send_fps=config["refresh_rate"],
                wifi_sleep=hardware["wifi"]["sleep"],
                power_limit_ma=hardware["hw"]["led"]["maxpwr"],samples=rows)
    (ROOT/"docs/_static/astra-live-health.json").write_text(json.dumps(result,indent=2))
    print(json.dumps(dict(send=config["refresh_rate"],
        physical_reported_fps=[r["wled_fps"] for r in rows],
        effect_age_start=start["effect_age_seconds"],effect_age_end=previous["effect_age_seconds"],
        frame_delivery=previous["frame_delivery"],
        input_available=previous["input_available"],wifi_sleep=result["wifi_sleep"],
        power_limit_ma=result["power_limit_ma"]),indent=2))
    print("PASS: no animation reset, no >100 ms send gaps, live WLED, safe audio-refresh refusal")


if __name__=="__main__":main()
