import numpy as np
import voluptuous as vol

from time import monotonic
from random import randint, uniform
from ledfx.effects.chromance_ripple import Ripple, RippleState
from ledfx.effects.chromance_config import segmentConnections, ledAssignments, led_order
from ledfx.effects.audio import AudioReactiveEffect
from ledfx.effects.temporal import TemporalEffect


nodeConnections = [
    [-1, -1, -1, -1, 0, -1],
    [-1, -1, 3, -1, 2, -1],
    [-1, -1, 5, -1, -1, -1],
    [-1, 0, -1, 12, -1, -1],
    [-1, 2, -1, 14, 7, 1],
    [-1, 4, 10, 16, -1, 3],
    [-1, -1, -1, 18, 11, 5],
    [-1, 7, -1, 13, -1, 6],
    [-1, 9, -1, 15, -1, 8],
    [-1, 11, -1, 17, -1, 10],
    [12, -1, 19, -1, -1, -1],
    [14, -1, 21, -1, 20, -1],
    [16, -1, 23, -1, 22, -1],
    [18, -1, -1, -1, 24, -1],
    [13, 20, 25, 29, -1, -1],
    [15, 22, 27, 31, 26, 21],
    [17, 24, -1, 33, 28, 23],
    [-1, 26, -1, 30, -1, 25],
    [-1, 28, -1, 32, -1, 27],
    [29, -1, 34, -1, -1, -1],
    [31, -1, 36, -1, 35, -1],
    [33, -1, -1, -1, 37, -1],
    [30, 35, 38, -1, -1, 34],
    [32, 37, -1, -1, 39, 36],
    [-1, 39, -1, -1, -1, 38]
]


rippleColors = [
    [150, 120, 80],
    [150, 90, 50],
    [150, 120, 20],
    [150, 100, 30],
    [150, 80, 30],
    [150, 90, 0],
]

intenseRippleColors = [
    [255, 0, 0],
    [255, 40, 20],
    [255, 30, 0]
]

segsToLight = [70, 71, 72, 73, 74, 75, 76, 77, 78, 79, 80, 81, 82, 83, 476, 477, 478, 479, 480, 481, 482, 483, 484, 485, 486, 487, 488, 489, 308, 309, 310, 311, 312, 313, 314, 315, 316, 317, 318, 319, 320, 321, 112, 113, 114, 115, 116, 117, 118, 119, 120, 121, 122, 123, 124, 125, 126, 127, 128, 129, 130, 131, 132, 133, 134, 135, 136, 137, 138, 139, 224, 225, 226, 227, 228, 229, 230, 231, 232, 233, 234, 235, 236, 237, 462, 463, 464, 465, 466, 467, 468, 469, 470, 471, 472, 473, 474, 475, 350, 351, 352, 353, 354, 355, 356, 357, 358, 359, 360, 361, 362, 363, 210, 211, 212, 213, 214, 215, 216, 217, 218, 219, 220, 221, 222, 223, 392, 393, 394, 395, 396, 397, 398, 399, 400, 401, 402, 403, 404, 405, 364, 365, 366, 367, 368, 369, 370, 371, 372, 373, 374, 375, 376, 377, 378, 379, 380, 381, 382, 383, 384, 385, 386, 387, 388, 389, 390, 391, 294, 295, 296, 297, 298, 299, 300, 301, 302, 303, 304, 305, 306, 307, 56, 57, 58, 59, 60, 61, 62, 63, 64, 65, 66, 67, 68, 69, 154, 155, 156, 157, 158, 159, 160, 161, 162, 163, 164, 165, 166, 167, 448, 449, 450, 451, 452, 453, 454, 455, 456, 457, 458, 459, 460, 461, 168, 169, 170, 171, 172, 173, 174, 175, 176, 177, 178, 179, 180, 181, 434, 435, 436, 437, 438, 439, 440, 441, 442, 443, 444, 445, 446, 447, 84, 85, 86, 87, 88, 89, 90, 91, 92, 93, 94, 95, 96, 97, 322, 323, 324, 325, 326, 327, 328, 329, 330, 331, 332, 333, 334, 335]


class ChromanceRippleEffect(AudioReactiveEffect, TemporalEffect):
    NAME = "Chromance-Erdtree"
    CATEGORY = "2D"

    CONFIG_SCHEMA = vol.Schema({
        vol.Optional(
            "heat_amount", default=1.0,
            description="Red surge on loud audio. Set to 0 for the original golden ripple effect.",
        ): vol.All(vol.Coerce(float), vol.Range(min=0.0, max=1.0)),
    })

    def on_activate(self, pixel_count):
        if pixel_count != 560:
            raise ValueError("Erdtree requires the 560-pixel Chromance layout")
        self.phase = 0.0
        self._led_order = np.asarray(led_order, dtype=np.intp)
        self._base_leds = np.asarray(segsToLight, dtype=np.intp)
        self._pixels = np.zeros((560, 3))
        self.r = np.zeros((40, 14, 3))
        self.ripples = [Ripple(i) for i in range(40)]
        self.heat = 0.0
        self.volumeHistory = np.zeros(60)
        self.vIdx = 0

    def lightSegment(self, pixels, segment, color, arr):
        leds = ledAssignments[segment]
        start, stop = min(leds), max(leds) + 1
        arr.extend(range(start, stop))
        pixels[start:stop] = np.maximum(pixels[start:stop], color)

    def lightPixels(self, pixels, indexes, color):
        pixels[indexes] = np.maximum(pixels[indexes], color)

    def audio_data_updated(self, data):
        # Preserve the original sensitivity and volume scale.
        volume = np.sum(self.melbank(filtered=True)) * 5
        self.vIdx = (self.vIdx + 1) % len(self.volumeHistory)
        self.volumeHistory[self.vIdx] = volume

    def render(self):
        # The startup controller owns hours; original animation steps run at
        # the device refresh rate (21 FPS on this tree).
        self.phase += 0.1
        volume = self.volumeHistory[self.vIdx]
        spawn_chance = 200
        colors = rippleColors
        if volume > 10:
            spawn_chance = 5
            colors = intenseRippleColors
        if volume > 20:
            spawn_chance = 1

        # Keep the original random calls, paths, colors, and ripple lifetimes.
        for ripple in self.ripples:
            if ripple.state == RippleState.dead:
                if randint(0, spawn_chance) == 0:
                    color = colors[randint(0, len(colors) - 1)]
                    ripple.start(
                        20 if randint(0, 1) == 1 else 15, 0, color,
                        uniform(0.6, 2), uniform(1000, 6000), 1,
                        nodeConnections, segmentConnections,
                    )
            else:
                ripple.advance(self.r)

        self.r *= 0.94
        self.r[np.average(self.r, axis=2) < 10] = 0

        # A full permutation overwrites the reusable output buffer each frame.
        pixels = self._pixels
        pixels[self._led_order] = self.r.reshape(560, 3)

        glow = self.phase % 20
        if glow > 10:
            glow = 10 - (glow % 10)
        base_color = (35 + glow, 15, 5 - glow / 2)
        pixels[self._base_leds] = np.maximum(pixels[self._base_leds], base_color)

        # Golden at rest; bounded red heat follows louder audio. Only the
        # displayed frame changes, so trails and ripple colors return to gold.
        heat_amount = self._config.get("heat_amount", 1.0)
        if heat_amount:
            target = min(1.0, max(0.0, (volume - 10.0) / 30.0))
            response = 0.2 if target > self.heat else 0.05
            self.heat += (target - self.heat) * response
            if self.heat < 0.0001:
                self.heat = 0.0
            heat = self.heat * heat_amount
            if heat:
                lit = np.any(pixels > 0, axis=1)
                pixels[lit, 0] = pixels[lit, 0] * (1.0 + heat * 1.5) + heat * 120.0
                pixels[lit, 1:] *= 1.0 - heat * 0.65
        else:
            self.heat = 0.0

        np.multiply(pixels, 1.0 + volume / 10.0, out=pixels)
        # LedFx clips after brightness/blur; early clipping alters the look.
        self.pixels = pixels
