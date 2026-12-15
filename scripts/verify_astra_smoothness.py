"""Continuity, between-frame attacks, quiet input and measured renderer cost."""
import importlib.util
import json
import logging.handlers
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import ledfx.effects.chromance_effect_erdtree_astra as current
from ledfx.effects.erdtree_profiles import LIVING_TREE_CONFIG
from scripts.verify_astra import Audio

BACKUP = Path.home()/"AppData/Roaming/.ledfx/backups/20261017-101118-pre-astra"
OUT = Path(__file__).resolve().parents[1]/"docs/_static/astra-smoothness.json"


def main():
    spec = importlib.util.spec_from_file_location("ledfx.effects.astra_smoothness_before",
        BACKUP/"source/ledfx/effects/chromance_effect_erdtree_astra.py")
    before = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(before)
    clock = SimpleNamespace(now=1000.)
    result = {}
    with patch.object(current,"monotonic",lambda:clock.now), \
         patch.object(before,"monotonic",lambda:clock.now):
        def create(module):
            effect = module.ChromanceErdtreeAstra(SimpleNamespace(),
                dict(LIVING_TREE_CONFIG,wander_amount=0,shimmer=0))
            effect.on_activate(560)
            return effect

        for label,module in (("before",before),("after",current)):
            clock.now = 1000.
            effect = create(module)
            # Straddle the former full-wave wrap at an infinitesimal time step.
            frames = []
            for phase in (effect._sap_length-1e-7,effect._sap_length+1e-7):
                effect._sap_phase = phase
                effect._render_living(0,0,0,0,0)
                frames.append(effect._pixels.copy())
            discontinuity = float(np.abs(frames[1]-frames[0]).max())

            # A sound wave's tail must also be continuous as it crosses an LED.
            note=None
            if module is current:
                effect._age=0
                effect._spawn_note(1.,effect._note_colors[0],0)
                note=effect._notes[-1]
                crossing=20/note[-2]
            else:
                crossing=(effect._sap_distance[np.flatnonzero(effect._branch)[0]]+.2)/(effect._sap_length/1.15)
            frames=[]
            for age in (crossing-1e-8,crossing+1e-8):
                effect._age=age
                if note is not None:effect._notes=[note]
                else:effect._pulses=[(0,1.,False)]
                effect._render_living(0,0,0,0,0)
                frames.append(effect._pixels.copy())
            tail_jump=float(np.abs(frames[1]-frames[0]).max())

            # A 16 ms click is gone by the time a 30 FPS renderer wakes.
            clock.now = 1000.
            effect = create(module)
            clock.now += 1/60
            effect.audio_data_updated(Audio(.001,(0,.8,.1)))
            clock.now += 1/60
            effect.audio_data_updated(Audio())
            effect.render()
            attack = float(effect._envelope[0])

            clock.now = 1000.
            quiet,signal = create(module),create(module)
            for i in range(1,5):
                clock.now = 1000+i/60
                quiet.audio_data_updated(Audio())
                signal.audio_data_updated(Audio(.0002,(0,.5,.1)))
                if i%2==0:
                    quiet.render()
                    signal.render()
            audible_delta = float(np.mean((signal.pixels-quiet.pixels)[signal._branch>0]))

            # Current RDP idle floor (-86 dBFS) must remain visually ambient.
            clock.now = 1000.
            effect = create(module)
            for i in range(1,601):
                clock.now = 1000+i/60
                effect.audio_data_updated(Audio(.000048,(.4,.4,.4)))
                if i%2==0:
                    effect.render()
            assert effect._envelope.max()==0
            assert effect._event_count==0

            # Warm both paths, then measure identical silent and musical frames.
            times=[]
            clock.now = 1000.
            effect = create(module)
            for i in range(2400):
                clock.now += 1/30
                effect.audio_data_updated(Audio(.004 if i%15<4 else .0002,(.8,.3,.2)))
                started=perf_counter()
                effect.render()
                if i>=400:times.append((perf_counter()-started)*1000)
            result[label] = dict(wrap_jump_max_rgb=round(discontinuity,5),
                musical_tail_jump_max_rgb=round(tail_jump,5),
                between_frame_click_level=round(attack,4),
                quiet_sound_brightness_delta_67ms=round(audible_delta,3),
                render_ms_p50=round(float(np.median(times)),3),
                render_ms_p95=round(float(np.percentile(times,95)),3))
        assert result["after"]["wrap_jump_max_rgb"]<.01,result
        assert result["after"]["musical_tail_jump_max_rgb"]<.01,result
        assert result["after"]["between_frame_click_level"]>.3,result
        assert result["before"]["between_frame_click_level"]==0,result
        assert result["after"]["quiet_sound_brightness_delta_67ms"]>2,result
        assert result["after"]["render_ms_p95"]<3,result
    OUT.write_text(json.dumps(result,indent=2),encoding="utf-8")
    print(json.dumps(result,indent=2))
    print("PASS: continuous wrap, captured short attacks, fast quiet-sound glow, idle-noise rejection")


if __name__=="__main__":main()
