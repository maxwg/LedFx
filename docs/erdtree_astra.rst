Chromance-Erdtree-Astra
======================

Created 2026-10-12 as a separate effect. The existing Chromance-Erdtree source
and look are retained. The physical device is wled-d9d5ab at wled.local;
the obsolete virtual wled / device hex at 192.168.50.45 is preserved but
disabled by the startup controller.

Music response revision and PCM verification
--------------------------------------------

The user subsequently requested stronger sound response and actual input-sample
tests. Active preset is now "Astra - Music Reactive". Earlier Calm Golden Tree
and Gentle Wandering Colors presets remain available.

music_mode is enabled and calm_speech is disabled. Selected values:
sensitivity 1.25, audio_impact 1.15, idle_glow 0.5, heat_amount 0.25,
shimmer 0.7, flow_speed 1.0, wander_amount 0.5, color_variety 0.65.
The active preset is also saved as the morning/sign-in effect.

Music mode lowers the amplitude gate from 0.0007 to 0.0001 (about -80 dBFS),
lowers the normalization floor from 0.025 to 0.003, and follows changing peaks
with a 2.5-second decay. Volume affects existing branches immediately. Bass
adds root brightness, frequency balance influences burst origin/color, mids
drive flow and highs drive leaf sparkle. Ambient streaks are less frequent,
making musical accents more distinct. Bright per-pixel peaks receive a soft
shoulder that preserves hue rather than hard-clipping channels.

Both MME and WASAPI capture of the selected RDP microphone measured about
-95 dBFS while no music was playing. The user confirmed there was no music.
That is below the intentional gate, not evidence of a failed microphone.

scripts/test_astra_pcm.py generates actual 30 kHz PCM, passes it through
LedFx's sample callback, aubio processing, melbanks and effect renderer.
It checks silence, a quiet 120-BPM loop, 70 Hz bass, 700 Hz mids, 6 kHz
treble, a louder mixed loop and return to silence. The transport is quantized
to signed 16-bit samples to match production Web Audio. The offline test
detected 8 quiet-loop beats in 4 seconds and 10 music accents in 5 seconds.

Run the same samples through the running server with:
.venv\\Scripts\\python.exe -m scripts.test_astra_pcm --live

The live test temporarily selects a named Web Audio input, feeds PCM through
the real WebSocket audio endpoint, samples rendered telemetry, and restores
the original microphone in finally. It changes the actual LED animation
during the test; it does not play test sound through speakers.

Recorded live average rendered brightness (0-255):
silence 22.63, quiet beat 48.16, bass 79.43, mids 62.93, treble 61.86,
mixed music 71.67. The sampled clipping metric was zero in every case.
The physical WLED remained in live DDP mode; its LED colors were not measured
with a camera. The selected RDP microphone was restored after the test.

Reproducible artifacts:
docs/_static/astra-test-samples.wav
docs/_static/astra-pcm-offline.json
docs/_static/astra-pcm-live.json

The WAV sequence is 0-2 s silence; 2-6 s quiet beat; 6-9 s bass;
9-12 s mids; 12-15 s treble; 15-20 s mixed music; 20-22 s silence.
Pre-revision snapshot: 20261012-201630-pre-astra under the existing backups
directory.

October 12 evening experiment
-----------------------------

The calmer Astra configuration was backed up at:
C:\Users\maxwg\AppData\Roaming\.ledfx\backups\20261012-200251-pre-astra
and saved as the UI preset "Astra - Calm Golden Tree".

Two optional controls add connected, random-walking streaks:
wander_amount controls density/strength (zero exactly disables the overlay),
and color_variety controls the share of scarlet/teal/blue/violet versus gold.
Streaks choose non-repeating segment paths and fade continuously through
junctions; at most twelve are active. Sound can fan several out from one node.

After the user reported chaotic response to Zoom speech, the active experiment
was tuned to sensitivity 0.7, audio_impact 0.45, heat_amount 0.25, shimmer 0.4,
flow_speed 0.85, wander_amount 0.5 and color_variety 0.55.
calm_speech is enabled: 80 ms attack, 450 ms release; bursts require a
bass-dominant low-frequency accent and are spaced at least 0.9 seconds apart.
This is a spectral heuristic, not a speech classifier. Conversation still
gently changes the glow; occasional bass-heavy speech may pass the gate.

A numerical-only GET endpoint at /api/virtuals/wled-d9d5ab/telemetry exposes
envelopes, input age, render time and active animation counts. It does not
return or record audio samples. scripts/inspect_astra_telemetry.py samples
eight seconds and prints aggregates. scripts/verify_astra_speech.py verifies
synthetic speech suppression while retaining bass accents.
scripts/verify_astra_wandering.py checks connected paths, palette variety,
bounded counts, quiet spawning and the zero-overlay setting.

Appearance and sound
--------------------

The original 560 physical LED addresses and established Erdtree branch mask
are unchanged. Gold-white branches grow from amber roots, with upward golden
waves, breathing glow and moving canopy sparkles. Audio immediately changes
existing branch brightness, independently of new ripple creation. Low-frequency
transients send waves upward, mids accelerate flow, highs brighten leaves,
and loud audio adds a red heat surge.

Rendering uses precomputed geometry, NumPy arrays and at most eight pulses.
Attack is 35 ms and release 240 ms, using elapsed time rather than frame count.
An amplitude noise floor and slowly decaying peak normalization give quieter
sound a visible response without treating digital silence as a beat. After
300 ms without audio callbacks the envelope releases to the golden ambient
animation. Audio is processed separately from the render loop.

Controls: sensitivity (default 1.5), audio_impact (1), idle_glow (0.65),
flow_speed (1), shimmer (0.65), heat_amount (0.8). Higher sensitivity improves
quiet microphone response. Set heat_amount to zero for an entirely golden
look. Select the original effect/preset to recover the previous behavior.

Reference review
----------------

Garywoo's mapping:
https://gist.github.com/Garywoo/b6cd1ea90cb5e17cc60b01ae68a2b770

This is a 560-address WLED permutation for logical hexagon/star/ear sections,
with instructions for four original LED outputs. It is a mapping, not a sound
animation. This installation reports an ESP8266 with ONE 560-LED output, so
the gist's GPIO configuration and WLED remap were not installed. Installing
another remap underneath LedFx's existing mapping would address LEDs twice.

Original Chromance:
https://github.com/ZackFreedman/Chromance
https://github.com/ZackFreedman/Chromance/blob/main/chromance-firmware/chromance-firmware.ino
https://github.com/ZackFreedman/Chromance/blob/main/chromance-firmware/ripple.h

Original Chromance uses reusable ripples traversing the connected segment
graph, fading trails, and automatic pulses when biometric input stops. Astra
retains the branching layout and always-moving fallback idea. Its renderer
and audio response are newly implemented in Python using this project's
existing geometry.

Startup and recovery
--------------------

The existing HKCU Run entry launches pythonw.exe and scripts/windows_startup.py
at Windows SIGN-IN. There is no Windows Task Scheduler task, and no visible
console. This does not power on a shut-down PC, sign Windows in, or wake sleep.

The local-time schedule is 08:30 through 21:29:59. At 21:30 the controller
streams black while keeping LedFx running. At 08:30 it selects Astra.
While the daytime schedule is unchanged, healthy manually chosen effects are
left alone; scheduled restart/the next morning selects the saved Astra config.

The October 10 and 11 logs show vanished RDP microphone open errors at 08:30,
interrupting activation. Audio now initializes silence before trying to open
the stream and retries every five seconds without aborting ambient effects.
Configured audio.prefer_default_input is true: the fallback is Windows'
default INPUT microphone, not automatic output loopback. Current named input
remains MME: Remote Audio. Windows/PortAudio can cache device discovery; a
completely new endpoint invisible to enumeration may still need a LedFx restart.

The controller isolates failures per virtual, restores missing/inactive or
paused output, and skips the disabled obsolete alias. WLED health checks run
every 30 seconds, verify the expected MAC, and attempt to restore a missing
live stream at most once per minute. Successful API requests are recovery
attempts; continuing live output is verified on subsequent hardware polls.
A per-user global mutex prevents duplicate controllers across RDP sessions.

The physical tree is configured for DDP with a target of 30 FPS. WLED's
observed live report was around 22-24 FPS during deployment; actual delivery
is affected by the controller and host/network timing. The 1500 mA WLED
power limit, wiring, boot presets and firmware were left unchanged.

Saved state and rollback
------------------------

Full pre-edit state, source, settings, WLED JSON and SHA256 manifest:
C:\Users\maxwg\AppData\Roaming\.ledfx\backups\20261012-193833-pre-astra

The LedFx user preset "Erdtree before Astra 2026-10-12" preserves the active
old effect's settings. Choose Chromance-Erdtree and that user preset for the
old look immediately. To make that choice persist after sign-in/the next
morning, also replace the tree's day_effects entry in:
C:\Users\maxwg\AppData\Roaming\.ledfx\windows-startup.json
with the matching effect from the saved startup settings, then relaunch the
hidden startup controller. Preserve the new disabled_virtuals/health_targets
and audio recovery settings when only reverting appearance.

Validation
----------

Run from D:\LedFx:

* .venv\Scripts\python.exe -m scripts.verify_astra
* .venv\Scripts\python.exe -m scripts.verify_audio_recovery
* .venv\Scripts\python.exe -m scripts.verify_startup_recovery
* .venv\Scripts\python.exe -m scripts.verify_windows_setup

Synthetic checks cover immediate sound response, no-audio fallback, nonfinite
input, bounded pulses, correct geometry, refresh-rate independence, no-device
activation, failed input open/close, recovery/cancellation, default-input-only
fallback, 09:00 partial failures, evening boundaries, and WLED identity/live
recovery limits.

Astra's recorded median render cost was 225.5 microseconds versus 704.55 for
the previous effect at volume 25 in one local run. This is a renderer benchmark,
not an end-to-end microphone/network latency measurement; the old effect's
random ripple population and machine load affect comparison. The synthetic
100 ms sound step increased mean red-channel brightness 3.28x. The 21-vs-60
FPS mean channel difference after four seconds was 0.018 on a 0-255 scale.

docs/_static/erdtree-astra-preview.gif is a synthetic geometry preview, not
a camera recording of the physical LEDs. scripts/check_live_startup.py briefly
sets managed output black and restores the real current schedule in finally.
