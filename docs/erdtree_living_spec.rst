Erdtree: living branches and independent colored notes
====================================================

Current revision
----------------

Frequent sounds now launch independent notes along connected branches from
different heights: bass from the roots, mids from the trunk and branch forks,
and treble directly in the canopy. Pitch within a band chooses the height,
with slight variation across repeated notes. Existing notes finish their own travel and fade; a new
note never clears them, restarts the sap or waits for a three-wave slot.
The 75 ms onset debounce rejects duplicate detections of the same attack,
while sustaining an eight-notes-per-second test with all 48 attacks followed.

Color follows the attack spectrum: bass is ember red, mids are warm pearl
white, and treble is a restrained icy blue. Mixed attacks blend these colors.
Each note keeps its own color, route, speed and lifetime. Overlaps blend only
on the LEDs they share, with smooth brightness compression. Golden idle flow
and occasional wandering lines remain underneath.

A short Hann-windowed spectrum reads the actual PCM blocks (normally 500
samples at 30 kHz) so color and band attacks do not inherit delayed, smoothed
bass from the previous sound. No microphone recordings are retained.

Verified with real PCM analysis: six out of six isolated attacks classified
correctly for each of bass, mids and treble; 48/48 mixed rapid notes; 12
simultaneous notes with no unfinished note removed; no hard clipping. Dense
render cost was about 0.60 ms median and 0.72 ms at the 95th percentile.

The entrance ramp is now 20 ms instead of 55 ms, and band attack smoothing is
10 ms instead of 20 ms. Across 24 input/frame phases at the saved 24 FPS,
real PCM-to-visible-note software response improved from 51.54 to 37.54 ms
median and from 69.65 to 55.65 ms at the 95th percentile. These figures exclude
microphone/RDP transport and physical WLED presentation. The physical
controller remains limited to roughly 24 FPS in the current setup.
Reproduce with scripts.verify_astra_note_latency. Origin tests place 70 Hz
notes around 8-13% of tree height, 700 Hz around 40-46%, and 6500 Hz around
76-81%, preserving the frequency color mapping and independent trails.

The updated 50-second preview compares this revision against the immediately
preceding version with all notes starting at the roots. It includes isolated red/white/blue phrases,
eight notes per second, music, silence and return to silence. Its frames are
recorded from the actual renderer. See docs/_static/living-tree/index.html
and run scripts.verify_astra_notes for the note-specific checks.

Pre-note source/config snapshot:
%APPDATA%/.ledfx/backups/20261017-103146-pre-astra.
Pre-distributed-origin/latency snapshot:
%APPDATA%/.ledfx/backups/20261017-104540-pre-astra.

The sections below retain the earlier design and repair history. The note
behavior above supersedes the earlier three-wave limit and golden audio waves.

The tree should feel alive before music starts. Its primary motion is golden
light climbing from roots through the actual connected branches. Music gives
that existing motion an intelligible accent; independent flashes must not
overwhelm it. The original mapping, microphone preference, schedule and WLED
electrical limit remain in place.

Visual behavior
---------------

* Silence: two broad golden sap fronts, about three seconds apart, advance
  continuously through graph junctions. A bright moving head has a warm
  trailing glow. Roots remain visible and the canopy breathes subtly.
* Rhythm: overlapping branch notes follow attacks across bass, mids and treble.
  Lifetimes belong to individual notes; arrivals never evict visible tails.
* Sound: a fast 28 ms attack brightens the existing branches and sap fronts.
  A slower glow follows sustained energy. Mids gently accelerate flow; treble
  gives the canopy a small smooth shimmer. Short attacks are held until the
  next LED frame so clicks cannot disappear between renders.
* Color: ember red through warm white to icy blue follows the spectrum.
  In silence, an occasional golden wisp appears every 8-13 seconds.
* Loud passages: retain golden hue and reserve red for a small root ember.
  Compress pixel peaks smoothly; avoid hard clipping and whole-tree flashes.

Verification
------------

The before/after visualizer uses the real Python renderer and the real LedFx
PCM analysis pipeline, not an independent approximation of the animation.
Its playback clock follows the generated WAV, with time-aligned recorded LED
frames and input/beat telemetry. Compare identical silence, quiet 120-BPM music,
normal music, mid/treble tones and return to silence. Inspect contact sheets,
playback and measured changes before deployment.

Acceptance requires strong visible motion during digital silence, unchanged
zero input envelope in silence, connected branch travel, bounded event/wisp
counts, clear quiet-music response, musical event timing close to known beats,
finite bounded RGB, zero hard clipping, and no sudden brightness drop from
event-list eviction. Preserve legacy presets by enabling this behavior only
with living_tree=true.

Operational polish from October 17 logs
--------------------------------------

The watchdog remained healthy. Its one controller restart followed a Windows
PermissionError replacing the status receipt; a diagnostic write must not
terminate LED control. Retry short file locks and report persistent failure
without throwing out of the loop.

Repeated wled.local resolution errors should use the last verified controller
IP with the existing MAC check. The saved RDP endpoint has also remained in a
stale PortAudio catalog for hours; use a bounded fresh-process microphone probe
to distinguish a genuinely absent RDP input from an endpoint available again.
When a fresh probe opens the intended/default input while the running instance
cannot, refresh PortAudio in place through /api/audio/devices/refresh. This
requires no open stream and the audio lifecycle lock. It must preserve effect
instances, animation phase and subscribers. Never restart the entire animation
for this recovery, and do not change to speaker loopback.

Implementation and results
--------------------------

Active preset: Astra - Living Branches. It is saved for Windows sign-in and
the existing 08:30-21:30 local schedule. Previous preset is preserved as
Astra - Music Reactive before Living Branches; the complete source/config
snapshot is in the 20261017-092713-pre-astra backup folder.

The 40-second recorded comparison is docs/_static/living-tree/index.html,
served locally at http://127.0.0.1:1236. Start its headless loopback-only server
with .venv/Scripts/pythonw.exe scripts/serve_living_preview.py. Playback has
sound, chapter selection and a scrubber. WAV byte-range support is implemented
and the controls were verified in the browser. The displayed LED data comes
from the same PCM callback, analysis, configuration and renderer as LedFx.
The new renderer is opt-in via living_tree; legacy presets keep their behavior.

Earlier golden-wave test, using 20 frames/second:

* Quiet 120 BPM sample: 16/16 beat accents, larger whole-scene brightness steps
  reduced from 9.905 to 2.544 (74% smaller).
* Full 120 BPM sample: 16/16 beat accents, steps reduced from 6.838 to 2.046
  (70% smaller).
* At most three main waves and two wisps, versus eight waves and twelve wisps
  in the previous profile during the same samples.
* Silent average rendered brightness 28.62 versus 21.01 before. Moving branch
  highlights span 177 red-channel levels at the 75th percentile, so the extra
  movement is substantially stronger than the static foundation.
* No hard clipping in the recorded samples. Median renderer work was about
  0.44 ms per frame in the recorded run.

These are renderer measurements, not a camera/photometer reading of the wall.
The hardware's existing 1500 mA limit remains unchanged.

The live server test subsequently injected quantized PCM over the production
Web Audio endpoint and observed eight quiet beat accents in four seconds and
ten full-music accents in five seconds, with no sampled clipping. Live DDP on
the physical WLED was confirmed. The saved RDP input was restored afterward.
The microphone subsequently returned and real input callbacks were confirmed
on October 17.

An additional deployment race was found and fixed: the HTTP server can close
before LedFx finishes writing config.json. Deployment and recovery now wait
for matching Python/config/port process identities to exit before reading or
rewriting persisted configuration. Unit checks cover still-saving processes,
transient/persistent file locks, DNS fallback, bounded microphone probing and
restoring an absent input by saved name.

Reproduce the recording and assertions:
.venv/Scripts/python.exe -m scripts.build_living_tree_preview
.venv/Scripts/python.exe -m scripts.verify_living_recovery
.venv/Scripts/python.exe -m scripts.test_astra_pcm --live

Smoothness and responsiveness repair, October 17
----------------------------------------------

Pre-change state is preserved in
%APPDATA%/.ledfx/backups/20261017-101118-pre-astra.

The Windows Python 3.12 monotonic clock reports 15.625 ms resolution. Astra
now uses perf_counter for animation and input timing. A periodic interpolated
sap profile removes a measured 105.56 RGB jump at the old head wrap. Musical
tails also have a smooth entrance: the former 13.70 RGB step is gone. Wave
and wisp limits prevent additional launches instead of removing visible tails.

Input peaks survive until the next frame and branches react with a 28 ms
attack. RMS dynamics are detected before FFT and gain smoothing so quiet
music can follow a loud voice without waiting for spectral gain to recover.
Idle RDP noise measured around -86 dBFS remains below the gate. The regression
suite includes a short between-frame click, quiet input, idle noise and loud
synthetic speech followed by quiet music. No microphone recording is stored.

The physical controller was also tested at several send rates. Sending
40-60 FPS made its reported FPS worse. With Wi-Fi sleep disabled, 24 FPS
was the most consistent tested cadence (WLED mostly reported about 25 FPS).
The saved rate is now 24 FPS, reducing DDP packet traffic by 20 percent from
the previous 30 FPS. Animation speed is time-based and does not slow down.
The existing 1500 mA electrical limit is unchanged.

The Wi-Fi setting and its application on connection are defined in the
`WLED 0.14 configuration source <https://github.com/Aircoookie/WLED/blob/v0.14.0/wled00/cfg.cpp>`_
and `connection source <https://github.com/Aircoookie/WLED/blob/v0.14.0/wled00/wled.cpp>`_.
Frame telemetry distinguishes actual DDP sends from the controller's reported
display FPS. Neither is a photometric measurement of the wall.

Additional reproducible checks:

* scripts.verify_astra_smoothness: continuity, short clicks, quiet sound and noise.
* scripts.test_astra_pcm --living --current-config: real DSP with the saved setup.
* scripts.test_astra_pcm --live: physical LED output, then restore the microphone.
* scripts.verify_live_astra_health: 30-second continuity and DDP gap observation.
* scripts.verify_audio_recovery: in-place RDP recovery, preserving subscriptions.

Final live sample results: eight quiet beats in four seconds, eight quiet
beats after loud synthetic speech, and ten full-music beats in five seconds.
No sampled channel clipping. Restored MME: Remote Audio after injection.
