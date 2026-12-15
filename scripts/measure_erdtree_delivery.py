"""Bounded comparison of configured send rate and reported physical WLED FPS."""
import json
from pathlib import Path
import time
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
BASE = "http://127.0.0.1:1234"
TREE = "wled-d9d5ab"


def request(url,body=None):
    req=Request(url, data=json.dumps(body).encode() if body is not None else None,
                headers={"Content-Type":"application/json"},
                method="PUT" if body is not None else "GET")
    with urlopen(req,timeout=5) as response:
        data=json.load(response)
    if data.get("status")=="failed":raise RuntimeError(str(data))
    return data


def main():
    original=request(BASE+"/api/devices/"+TREE)
    info=request("http://192.168.4.31/json/info")
    if info.get("mac")!="4cebd6d9d5ab":raise RuntimeError("Wrong controller")
    result=[]
    try:
        for fps in (24,25,30,35,40):
            request(BASE+"/api/devices/"+TREE,{"config":dict(original,refresh_rate=fps)})
            time.sleep(3)
            rows=[]
            for _ in range(8):
                time.sleep(1)
                telemetry=request(BASE+f"/api/virtuals/{TREE}/telemetry")
                info=request("http://192.168.4.31/json/info")
                rows.append({"wled_fps":info["leds"]["fps"],
                             "delivery":telemetry["frame_delivery"],
                             "effect_age":telemetry["effect_age_seconds"]})
            row={"requested_fps":fps,"samples":rows}
            result.append(row)
            print(json.dumps(row),flush=True)
    finally:
        request(BASE+"/api/devices/"+TREE,{"config":original})
    (ROOT/"docs/_static/astra-delivery-rates.json").write_text(json.dumps(result,indent=2))


if __name__=="__main__":main()
