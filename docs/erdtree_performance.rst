Erdtree appearance and performance
=================================

Erdtree uses its original golden idle glow, ripple colors, paths, lifetimes,
audio sensitivity and spawning thresholds. The 560-pixel tree is configured
at its original 21 FPS cadence. Movement is per render frame, so changing
the device refresh rate changes animation speed and trail density.

The Heat amount control ranges from 0 to 1. At 0 the renderer matches the
original golden effect. At 1 the golden base gains a strong red surge on
louder audio. Heat eases out on silence and changes only the displayed
frame; it does not compound trail brightness or permanently recolor ripples.
Both elements are enabled in the current setup.

CPU optimizations are vectorized LED mapping and glow compositing,
reusable output buffers, and removal of unnecessary full-frame copies and
timing calculations. Clipping stays in LedFx's normal output pipeline,
after effect brightness and blur.

Verification
------------

Run from D:/LedFx::

    .venv/Scripts/python.exe -m scripts.verify_erdtree_performance
    .venv/Scripts/python.exe -m scripts.verify_windows_setup

The first command checks 840 deterministic frames against the original
source blob 38b259772f214e140bd04375e201543ee3e8b88c with identical clock,
audio levels, and random sequence. Golden-only output is exactly equal.
It also checks that heat settles back to the golden glow and measures
render time in microseconds. It does not contact the physical LEDs.

Measured on 2026-10-09: original 957 microseconds per render, optimized
golden-only 232 microseconds, golden plus red heat 271 microseconds.
The combined mode takes about 3.5 times less render time than the original
scalar implementation in this benchmark. These are renderer measurements,
not a claim about full application CPU or transport frame rate.

Windows sign-in startup and 08:30-21:30 local LED hours remain controlled by
scripts/windows_startup.py. The current WLED device at wled.local is stored
in the daytime snapshot alongside the existing virtual.
