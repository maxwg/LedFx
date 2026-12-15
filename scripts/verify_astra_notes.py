"""Real PCM note colors, dense attacks, independent lifetimes and a visual proof."""
import json
import logging.handlers
from pathlib import Path
import time
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageDraw
import ledfx.effects.audio as audio
import ledfx.effects.chromance_effect_erdtree_astra as module
from ledfx.effects.erdtree_profiles import LIVING_TREE_CONFIG
from scripts.verify_audio_recovery import Timer, core
from scripts.build_living_tree_preview import draw_frame

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/"docs/_static/living-tree"
RATE=audio.MIC_RATE
BLOCK=RATE//60


def note_samples(t,frequency,period=.125):
    phase=t%period
    return (.018*np.sin(2*np.pi*frequency*t)*np.exp(-phase/.018)).astype(np.float32)


def main():
    clock=SimpleNamespace(now=1000.)
    report={}
    snapshots=[]
    with patch.object(audio.AudioInputSource,"activate",lambda self:None), \
         patch.object(audio.threading,"Timer",Timer), \
         patch.object(module,"monotonic",lambda:clock.now):
        def create():
            clock.now=1000.
            led=core()
            source=audio.AudioAnalysisSource(led,{})
            effect=module.ChromanceErdtreeAstra(led,LIVING_TREE_CONFIG)
            effect.on_activate(560)
            effect._rng=np.random.default_rng(721)
            source.subscribe(lambda:effect.audio_data_updated(source))
            return source,effect

        for band,frequency in enumerate((70,700,6500)):
            source,effect=create()
            for i in range(180):
                clock.now=1000+i/60
                t=(np.arange(BLOCK)+i*BLOCK)/RATE
                source._audio_sample_callback(note_samples(t,frequency,period=.5)[:,None],BLOCK,None,None)
                if i%2==0:effect.render()
            colors=np.array([note[2] for note in effect._notes])
            assert len(colors)>0
            color=colors.mean(axis=0)
            assert effect._note_counts[band]>=5,effect._note_counts
            assert sum(effect._note_counts)-effect._note_counts[band]<=1,effect._note_counts
            report[("bass","mids","treble")[band]]=dict(counts=effect._note_counts.tolist(),
                color_rgb=color.round(1).tolist(),
                origin_height_min=round(min(effect._note_origin_heights[band]),3),
                origin_height_max=round(max(effect._note_origin_heights[band]),3))
            origins=effect._note_origin_heights[band]
            low,high=((0,.26),(.28,.61),(.62,.90))[band]
            assert low<=min(origins)<=max(origins)<=high,origins
            assert max(origins)-min(origins)>.02,"Repeated notes need varied origins"
            snapshots.append(effect.pixels.copy())
        assert report["bass"]["color_rgb"][0]>report["bass"]["color_rgb"][1]*3
        assert min(report["mids"]["color_rgb"])>175
        assert report["treble"]["color_rgb"][2]>report["treble"]["color_rgb"][0]*1.8

        source,effect=create()
        times=[]
        previous=[]
        max_active=0
        for i in range(360):
            clock.now=1000+i/60
            t=(np.arange(BLOCK)+i*BLOCK)/RATE
            # Eight attacks per second, cycling bass, mids, and high notes.
            band=int((i/60)//.125)%3
            source._audio_sample_callback(note_samples(t,(70,700,6500)[band])[:,None],BLOCK,None,None)
            if i%2==0:
                started=time.perf_counter()
                effect.render()
                times.append((time.perf_counter()-started)*1000)
                for note in previous:
                    if effect._age-note[0]<note[-1]:
                        assert any(note is current for current in effect._notes),"A new note erased an unfinished note"
                previous=list(effect._notes)
                max_active=max(max_active,len(previous))
                assert effect.pixels.max()<250
        assert effect._event_count>=44,effect._event_count  # 48 known attacks.
        assert max_active>3,max_active
        dense_events=effect._event_count
        dense_age=effect._age
        snapshots.append(effect.pixels.copy())
        # Pause neither the sap nor existing notes when the audio finishes.
        for i in range(360,660):
            clock.now=1000+i/60
            source._audio_sample_callback(np.zeros((BLOCK,1),np.float32),BLOCK,None,None)
            if i%2==0:effect.render()
        assert not effect._notes and effect._event_count==dense_events
        assert effect._age>dense_age+4.9
        assert effect.pixels.mean()>15
        report["dense_8hz"]=dict(expected_attacks=48,spawned_notes=dense_events,max_concurrent=max_active,
            render_ms_p50=round(float(np.median(times)),3),
            render_ms_p95=round(float(np.percentile(times,95)),3),
            unfinished_notes_erased=0,hard_clipping=0)
    OUT.mkdir(exist_ok=True)
    coordinates,_=module.tree_geometry()
    sheet=Image.new("RGB",(1040,900),(8,11,13))
    labels=("BASS / ember red", "MIDS / warm pearl", "TREBLE / icy blue", "8 NOTES PER SECOND / overlapping")
    draw=ImageDraw.Draw(sheet)
    for i,(label,pixels) in enumerate(zip(labels,snapshots)):
        x,y=(i%2)*520,(i//2)*450
        sheet.paste(draw_frame(pixels,coordinates),(x,y+28))
        draw.text((x+15,y+8),label,fill=(235,209,158))
    sheet.save(OUT/"colored-notes.png")
    (OUT/"note-tests.json").write_text(json.dumps(report,indent=2))
    print(json.dumps(report,indent=2))
    print("PASS: bass/white/blue mapping, 8 Hz attacks, no unfinished-note eviction, smooth return to idle")


if __name__=="__main__":main()
