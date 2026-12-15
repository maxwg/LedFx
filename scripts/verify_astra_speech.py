"""Speech syllables should not be treated as bass beats in calm speech mode."""
from unittest.mock import patch
import numpy as np
from scripts.verify_astra import CLOCK, Audio, create, step, module


def count_bursts(speech_mode, bass_music):
    CLOCK.now=1000
    effect=create()
    effect._config.update(calm_speech=speech_mode, sensitivity=.7, audio_impact=.45,
                          heat_amount=.25, wander_amount=.5, color_variety=.55)
    effect._rng=np.random.default_rng(412)
    previous=-1e9
    births=[]
    for frame in range(360):
        age=frame/30
        pulse=np.exp(-((age % (.99 if bass_music else .32))/.10)**2)
        bands=(.95*pulse,.10,.05) if bass_music else (.10*pulse,.9*pulse,.45*pulse)
        step(effect,age,Audio(.002+.04*pulse,bands))
        if effect._last_pulse != previous:
            births.append(effect._last_pulse)
            previous=effect._last_pulse
        assert len(effect._wanderers)<=12
    return births


with patch.object(module,"monotonic",lambda:CLOCK.now):
    normal=count_bursts(False,False)
    speech=count_bursts(True,False)
    music=count_bursts(True,True)
    assert len(normal)>8
    assert not speech
    assert len(music)>=5
    assert np.min(np.diff(music))>=.9
    print(f"PASS: synthetic speech bursts {len(normal)} -> {len(speech)}; bass music retains {len(music)} accents in 12 seconds, spaced >=0.9 seconds")
