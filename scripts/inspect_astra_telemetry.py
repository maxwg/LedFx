"""Sample only numeric audio/render/output metrics for eight seconds."""
import asyncio
import base64
import json
import time
import aiohttp
import numpy as np

BASE="http://127.0.0.1:1234"
TREE="wled-d9d5ab"


async def main():
    frames, samples = [], []
    async with aiohttp.ClientSession() as client:
        async def output():
            async with client.ws_connect(BASE+"/api/websocket") as ws:
                await ws.send_json({"id":1,"type":"subscribe_event",
                                    "event_type":"visualisation_update",
                                    "event_filter":{"vis_id":TREE,"is_device":False}})
                end=time.monotonic()+8
                while time.monotonic()<end:
                    try:
                        message=await ws.receive_json(timeout=2)
                    except asyncio.TimeoutError:
                        continue
                    event=message.get("event",message)
                    p=event.get("pixels")
                    if p is not None:
                        a=(np.frombuffer(base64.b64decode(p),dtype=np.uint8).reshape(-1,3)
                           if isinstance(p,str) else np.array(p).T)
                        frames.append([a.mean(), (a>=250).mean()])
        async def metrics():
            for _ in range(40):
                async with client.get(BASE+f"/api/virtuals/{TREE}/telemetry") as response:
                    data=await response.json()
                    if "level" in data:
                        samples.append(data)
                await asyncio.sleep(.2)
        await asyncio.gather(output(),metrics())
    result={"seconds":8,"output_samples":len(frames),"telemetry_samples":len(samples)}
    if frames:
        a=np.array(frames)
        result["brightness_p10_p50_p90"]=np.percentile(a[:,0],[10,50,90]).round(2).tolist()
        result["clipped_channels_p95"]=round(float(np.percentile(a[:,1],95)),4)
    if samples:
        for key in ["level","bass","mids","highs","render_ms","active_streaks","active_waves"]:
            result[key+"_p50_p95"]=np.percentile([s[key] for s in samples],[50,95]).round(3).tolist()
        result["latest_audio_age_seconds"]=samples[-1]["audio_age_seconds"]
        result["calm_speech"]=samples[-1]["calm_speech"]
        result["observed_bursts"]=sum(
            a["last_burst_age_seconds"] is not None and b["last_burst_age_seconds"] is not None
            and b["last_burst_age_seconds"]<a["last_burst_age_seconds"]
            for a,b in zip(samples,samples[1:]))
    print(json.dumps(result,indent=2))


if __name__=="__main__":
    asyncio.run(main())
