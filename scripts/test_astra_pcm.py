"""Real PCM sample tests through LedFx analysis; optional live Web Audio injection."""
import argparse
import asyncio
import base64
import json
import logging.handlers
from pathlib import Path
import time
from types import SimpleNamespace
from unittest.mock import patch
import wave

import aiohttp
import numpy as np
import ledfx.effects.audio as audio_module
import ledfx.effects.chromance_effect_erdtree_astra as effect_module
from scripts.verify_audio_recovery import Timer, core
from ledfx.effects.erdtree_profiles import MUSIC_REACTIVE_CONFIG as MUSIC_CONFIG
from ledfx.effects.erdtree_profiles import LIVING_TREE_CONFIG

RATE=audio_module.MIC_RATE
BLOCK=RATE//60
CASES=[("silence",2),("quiet_beat",4),("bass",3),("mids",3),("treble",3),
       ("speech",3),("silence_reset",2),("quiet_after_speech",4),
       ("music",5),("bass_notes",2),("mid_notes",2),("high_notes",2),
       ("dense_notes",4),("silence_after",3)]


def samples(name,t):
    if name.startswith("silence"):
        return np.zeros_like(t,dtype=np.float32)
    if name.endswith("_notes"):
        period=.125 if name=="dense_notes" else .5
        frequency={"bass_notes":70,"mid_notes":700,"high_notes":6500}.get(name)
        if frequency is None:
            frequency=np.array([70,700,6500])[np.floor((t+1e-7)/period).astype(int)%3]
        return (.018*np.sin(2*np.pi*frequency*t)*np.exp(-(t%period)/.018)).astype(np.float32)
    if name=="bass":
        return (.025*np.sin(2*np.pi*70*t)).astype(np.float32)
    if name=="mids":
        return (.025*np.sin(2*np.pi*700*t)).astype(np.float32)
    if name=="treble":
        return (.025*np.sin(2*np.pi*6000*t)).astype(np.float32)
    if name=="speech":
        syllable=(.5+.5*np.sin(2*np.pi*3.1*t))**2
        voiced=(np.sin(2*np.pi*155*t)+.6*np.sin(2*np.pi*620*t)
                +.3*np.sin(2*np.pi*1240*t))
        return (.03*syllable*voiced).astype(np.float32)
    beat=t%.5
    kick=np.sin(2*np.pi*(65*beat+2*(1-np.exp(-beat*20))))*np.exp(-beat/.085)
    hat=(np.sin(2*np.pi*6200*t)+.6*np.sin(2*np.pi*8700*t))*np.exp(-(t%.25)/.022)
    notes=np.array([330,440,550,660])[np.floor(t*2).astype(int)%4]
    melody=np.sin(2*np.pi*notes*t)*(.3+.7*np.exp(-beat/.20))
    value=.038*kick+.008*hat+.009*melody
    if name.startswith("quiet"):
        value*=.04
    return value.astype(np.float32)


def summary(rows):
    a=np.asarray(rows)
    return {"input_rms_max":round(float(a[:,0].max()),6),
            "level_p95":round(float(np.percentile(a[:,1],95)),3),
            "bass_p95":round(float(np.percentile(a[:,2],95)),3),
            "mids_p95":round(float(np.percentile(a[:,3],95)),3),
            "highs_p95":round(float(np.percentile(a[:,4],95)),3),
            "brightness_mean":round(float(a[:,5].mean()),2),
            "clipped_channels_p95":round(float(np.percentile(a[:,6],95)),4)}


def offline(living=False,current_config=False):
    result={}
    clock=SimpleNamespace(now=1000.)
    with patch.object(audio_module.AudioInputSource,"activate",lambda self:None), \
         patch.object(audio_module.threading,"Timer",Timer), \
         patch.object(effect_module,"monotonic",lambda:clock.now):
        led=core()
        audio_config={}
        if current_config:
            from urllib.request import urlopen
            with urlopen("http://127.0.0.1:1234/api/config",timeout=5) as response:
                actual=json.load(response)
            for key in ("melbanks","melbank_collection"):
                if key in actual:led.config[key]=actual[key]
            audio_config=actual.get("audio",{})
        source=audio_module.AudioAnalysisSource(led,audio_config)
        effect=effect_module.ChromanceErdtreeAstra(led,LIVING_TREE_CONFIG if living else MUSIC_CONFIG)
        effect.on_activate(560)
        effect._rng=np.random.default_rng(731)
        source.subscribe(lambda:effect.audio_data_updated(source))
        frames_total=0
        output_wave=[]
        for name,duration in CASES:
            rows=[]
            burst_times=[]
            previous=effect._last_pulse
            for frame in range(duration*60):
                t=(np.arange(BLOCK)+frame*BLOCK)/RATE
                pcm=samples(name,t)
                # Match the production Web Audio signed-16-bit transport.
                pcm=(np.clip(pcm,-1,1)*32767).astype("<i2")
                output_wave.append(pcm)
                decoded=pcm.astype(np.float32)/32767
                clock.now=1000+frames_total/60
                source._audio_sample_callback(decoded[:,None],BLOCK,None,None)
                if frame%2==0:
                    effect.render()
                    rows.append([getattr(effect,"_input_rms",0),*effect._envelope,
                                 effect.pixels.mean(),(effect.pixels>=250).mean()])
                    if effect._last_pulse!=previous:
                        burst_times.append(frame/60)
                        previous=effect._last_pulse
                frames_total+=1
            result[name]=summary(rows)
            result[name]["bursts"]=len(burst_times)
        assert result["silence"]["level_p95"]==0
        assert result["quiet_beat"]["level_p95"]>.15, result["quiet_beat"]
        if living:
            assert result["quiet_beat"]["bursts"]>=7,result["quiet_beat"]
            assert result["quiet_after_speech"]["bursts"]>=7,result["quiet_after_speech"]
        else:
            assert result["quiet_beat"]["brightness_mean"]>result["silence"]["brightness_mean"]*1.25
        assert result["music"]["bursts"]>=6,result["music"]
        assert result["bass"]["bass_p95"]>result["bass"]["highs_p95"]
        assert result["treble"]["highs_p95"]>result["treble"]["bass_p95"]
        assert effect._envelope.max()<.002,effect._envelope
        out=Path(__file__).resolve().parents[1]/"docs"/"_static"
        with wave.open(str(out/"astra-test-samples.wav"),"wb") as f:
            f.setnchannels(1);f.setsampwidth(2);f.setframerate(RATE)
            f.writeframes(np.concatenate(output_wave).tobytes())
        filename="astra-pcm-living-offline.json" if living else "astra-pcm-offline.json"
        (out/filename).write_text(json.dumps(result,indent=2),encoding="utf-8")
    print(json.dumps(result,indent=2))


async def live():
    base="http://127.0.0.1:1234"
    client_name="Astra sample test"
    async with aiohttp.ClientSession() as http:
        async def request(path,method="GET",body=None):
            async with http.request(method,base+path,json=body) as r:
                result=await r.json()
                if r.status>=400 or result.get("status")=="failed":
                    raise RuntimeError(str(result))
                return result
        original=await request("/api/audio/devices")
        original_config=(await request("/api/config")).get("audio", {})
        original_name=original_config.get("audio_device_name") or original["devices"].get(str(original["active_device_index"]))
        if not original_name:
            raise RuntimeError("No saved input preference to restore after the sample test")
        living=(await request("/api/virtuals/wled-d9d5ab/effects"))["effect"]["config"].get("living_tree",False)
        results={}
        async with http.ws_connect(base+"/api/websocket") as ws:
            try:
                await ws.send_json({"id":1,"type":"audio_stream_start","client":client_name})
                await asyncio.sleep(.25)
                devices=await request("/api/audio/devices")
                index=next(int(k) for k,v in devices["devices"].items()
                           if v=="WEB AUDIO: "+client_name)
                await request("/api/audio/devices","PUT",{"index":index})
                msg_id=2
                for name,duration in CASES:
                    rows=[]
                    initial_status=await request("/api/virtuals/wled-d9d5ab/telemetry")
                    initial_events=initial_status.get("musical_events",0)
                    max_notes=0
                    start=time.perf_counter()
                    for frame in range(duration*60):
                        t=(np.arange(BLOCK)+frame*BLOCK)/RATE
                        pcm=(samples(name,t)*32767).astype("<i2")
                        await ws.send_json({"id":msg_id,"type":"audio_stream_data_v2",
                                            "client":client_name,
                                            "data":base64.b64encode(pcm.tobytes()).decode("ascii")})
                        msg_id+=1
                        if frame%6==0:
                            d=await request("/api/virtuals/wled-d9d5ab/telemetry")
                            max_notes=max(max_notes,d.get("active_notes",0))
                            rows.append([d["input_rms"],d["level"],d["bass"],d["mids"],d["highs"],
                                         d["mean_brightness"],d["clipped_channels"]])
                        await asyncio.sleep(max(0,start+(frame+1)/60-time.perf_counter()))
                    results[name]=summary(rows)
                    final_status=await request("/api/virtuals/wled-d9d5ab/telemetry")
                    results[name]["musical_events"]=final_status.get("musical_events",0)-initial_events
                    results[name]["max_concurrent_notes"]=max_notes
                    results[name]["notes_by_band"]={band:count-initial_status.get("notes_by_band",{}).get(band,0)
                                                    for band,count in final_status.get("notes_by_band",{}).items()}
                    results[name]["note_origins"]=final_status.get("note_origins",{})
                    print(name,json.dumps(results[name]),flush=True)
            finally:
                # Restore while the temporary Web Audio entry still exists.
                devices=await request("/api/audio/devices")
                restored=next((int(k) for k,v in devices["devices"].items() if v==original_name),None)
                await request("/api/audio/devices","PUT",{"index":restored} if restored is not None else {"name":original_name})
                await ws.send_json({"id":msg_id+1 if "msg_id" in locals() else 9999,
                                    "type":"audio_stream_stop","client":client_name})
                print("Restored input:",original_name,flush=True)
        out=Path(__file__).resolve().parents[1]/"docs"/"_static"/"astra-pcm-live.json"
        out.write_text(json.dumps(results,indent=2),encoding="utf-8")
        assert results["quiet_beat"]["level_p95"]>.15
        if living:
            assert results["quiet_beat"]["musical_events"]>=7
            assert results["quiet_after_speech"]["musical_events"]>=7
            assert results["music"]["musical_events"]>=8
            assert results["silence"]["musical_events"]==0
            assert results["dense_notes"]["musical_events"]>=29,results["dense_notes"]
            assert results["dense_notes"]["max_concurrent_notes"]>3
            for case,band in (("bass_notes","bass"),("mid_notes","mids"),("high_notes","treble")):
                assert results[case]["notes_by_band"][band]>=3,results[case]
            for band,low,high in (("bass",0,.26),("mids",.28,.61),("treble",.62,.9)):
                origins=results["dense_notes"]["note_origins"][band]
                assert low<=origins["min_height"]<=origins["max_height"]<=high,origins
        else:
            assert results["music"]["brightness_mean"]>results["silence"]["brightness_mean"]*1.5
        print("PASS: live PCM -> audio analysis -> Astra -> WLED; input restored")


if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--live",action="store_true")
    p.add_argument("--living",action="store_true")
    p.add_argument("--current-config",action="store_true")
    args=p.parse_args()
    if args.live:asyncio.run(live())
    else:offline(args.living,args.current_config)
