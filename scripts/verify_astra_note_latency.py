"""Compare real PCM -> visible note at 24 FPS across varied audio/frame phases.

This measures the software response only; microphone/RDP/WLED delays are external.
"""
import importlib.util
import json
import logging.handlers
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import ledfx.effects.audio as audio
import ledfx.effects.chromance_effect_erdtree_astra as current
from ledfx.effects.erdtree_profiles import LIVING_TREE_CONFIG
from scripts.verify_audio_recovery import Timer, core

BACKUP=Path.home()/"AppData/Roaming/.ledfx/backups/20261017-104540-pre-astra"
OUT=Path(__file__).resolve().parents[1]/"docs/_static/living-tree/note-latency.json"


def main():
    spec=importlib.util.spec_from_file_location("ledfx.effects.astra_latency_before",
        BACKUP/"source/ledfx/effects/chromance_effect_erdtree_astra.py")
    before=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(before)
    clock=SimpleNamespace(now=1000.)
    result={}
    with patch.object(audio.AudioInputSource,"activate",lambda self:None), \
         patch.object(audio.threading,"Timer",Timer), \
         patch.object(current,"monotonic",lambda:clock.now), \
         patch.object(before,"monotonic",lambda:clock.now):
        for name,module in (("before",before),("after",current)):
            delays=[]
            for trial in range(24):
                clock.now=1000.
                led=core()
                source=audio.AudioAnalysisSource(led,{})
                effect=module.ChromanceErdtreeAstra(led,LIVING_TREE_CONFIG)
                effect.on_activate(560)
                source.subscribe(lambda:effect.audio_data_updated(source))
                onset=.22+trial/24*.042
                events=[(i/60,0,i) for i in range(1,48)]
                events += [(i/24,1,i) for i in range(1,20)]
                found=False
                for stamp,kind,index in sorted(events):
                    clock.now=1000+stamp
                    if kind==0:
                        t=(np.arange(audio.MIC_RATE//60)+(index-1)*(audio.MIC_RATE//60))/audio.MIC_RATE
                        pcm=.018*np.sin(2*np.pi*700*t)*((t>=onset)&(t<onset+.035))
                        source._audio_sample_callback(pcm.astype(np.float32)[:,None],len(pcm),None,None)
                    else:
                        effect.render()
                        # alpha ~42% at this weight, a plainly visible colored head.
                        if stamp>=onset and effect._note_weights.max()>=.30:
                            delays.append((stamp-onset)*1000)
                            found=True
                            break
                assert found,(name,trial)
            result[name]=dict(trials=len(delays),software_response_ms_p50=round(float(np.median(delays)),2),
                software_response_ms_p95=round(float(np.percentile(delays,95)),2))
    assert result["after"]["software_response_ms_p50"] <= result["before"]["software_response_ms_p50"]-10,result
    assert result["after"]["software_response_ms_p95"]<85,result
    OUT.write_text(json.dumps(result,indent=2))
    print(json.dumps(result,indent=2))
    print("PASS: lower PCM-to-visible-note delay across 24 frame phases")


if __name__=="__main__":main()
