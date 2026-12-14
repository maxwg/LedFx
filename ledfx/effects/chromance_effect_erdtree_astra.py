"""A golden, continuously living Erdtree on the original 560-LED Chromance.

Geometry comes from this project's Chromance mapping (Zack Freedman/Voidstar).
No WLED remapping or hardware pin changes are required.
"""
from time import perf_counter
from collections import deque
import heapq
import numpy as np
import voluptuous as vol

from ledfx.effects.audio import AudioReactiveEffect, MIC_RATE
from ledfx.effects.chromance_config import nodeConnections, segmentConnections, led_order
from ledfx.effects.chromance_effect_erdtree import segsToLight

# Windows' monotonic clock has 15.6 ms ticks on Python 3.12. Use the same
# high-resolution clock as frame delivery; retain the name for recorded tests.
monotonic = perf_counter


def tree_geometry():
    """Return physical LED coordinates and the established Erdtree branch mask."""
    directions = np.array([(0, 1), (np.sqrt(3)/2, .5), (np.sqrt(3)/2, -.5),
                           (0, -1), (-np.sqrt(3)/2, -.5), (-np.sqrt(3)/2, .5)])
    nodes = {24: np.zeros(2)}
    pending = [24]
    while pending:
        node = pending.pop()
        for direction, segment in enumerate(nodeConnections[node]):
            if segment < 0:
                continue
            a, b = segmentConnections[segment]
            other = b if a == node else a
            point = nodes[node] + directions[direction]
            if other not in nodes:
                nodes[other] = point
                pending.append(other)
            elif not np.allclose(nodes[other], point):
                raise ValueError("Inconsistent Chromance geometry")
    coordinates = np.empty((560, 2), dtype=np.float32)
    order = np.asarray(led_order)
    fraction = ((np.arange(14) + .5) / 14)[:, None]
    for segment, (top, bottom) in enumerate(segmentConnections):
        coordinates[order[segment*14:(segment+1)*14]] = (
            nodes[bottom] + fraction * (nodes[top] - nodes[bottom]))
    branch = np.zeros(560, dtype=np.float32)
    branch[np.asarray(segsToLight)] = 1
    return coordinates, branch


class ChromanceErdtreeAstra(AudioReactiveEffect):
    NAME = "Chromance-Erdtree-Astra"
    CATEGORY = "2D"
    CONFIG_SCHEMA = vol.Schema({
        vol.Optional("sensitivity", default=1.5, description="Microphone response gain"):
            vol.All(vol.Coerce(float), vol.Range(min=.25, max=4)),
        vol.Optional("audio_impact", default=1.0, description="Sound-driven glow and waves"):
            vol.All(vol.Coerce(float), vol.Range(min=0, max=2)),
        vol.Optional("idle_glow", default=.65, description="Golden tree brightness in silence"):
            vol.All(vol.Coerce(float), vol.Range(min=.1, max=1)),
        vol.Optional("flow_speed", default=1.0, description="Branch flow and ripple speed"):
            vol.All(vol.Coerce(float), vol.Range(min=.25, max=3)),
        vol.Optional("shimmer", default=.65, description="Golden leaf sparkle"):
            vol.All(vol.Coerce(float), vol.Range(min=0, max=1)),
        vol.Optional("heat_amount", default=.8, description="Red-gold surge on loud sound"):
            vol.All(vol.Coerce(float), vol.Range(min=0, max=1)),
        vol.Optional("wander_amount", default=0.0, description="Random branching streaks and sound-triggered starbursts; 0 restores calm Astra"):
            vol.All(vol.Coerce(float), vol.Range(min=0, max=1)),
        vol.Optional("music_mode", default=False, description="Sensitive music dynamics with a lower noise gate and distinct bass, mids and treble"):
            bool,
        vol.Optional("living_tree", default=False, description="Continuous golden branch flow with restrained musical accents"):
            bool,
        vol.Optional("ambient_flow", default=.85, description="Strength of the upward golden sap in silence"):
            vol.All(vol.Coerce(float), vol.Range(min=0, max=1.5)),
        vol.Optional("calm_speech", default=False, description="Smooth speech; reserve bursts for bass-dominant accents"):
            bool,
        vol.Optional("color_variety", default=.7, description="Chance of teal, blue, violet or scarlet streaks instead of gold"):
            vol.All(vol.Coerce(float), vol.Range(min=0, max=1)),
    })

    def on_activate(self, pixel_count):
        if pixel_count != 560:
            raise ValueError("Chromance-Erdtree-Astra requires the 560-pixel Chromance layout")
        coordinates, self._branch = tree_geometry()
        self._x = coordinates[:, 0]
        self._height = coordinates[:, 1] / 4
        self._canopy = np.clip((self._height - .40) * 3, 0, 1)
        self._distance = self._height + np.abs(self._x) * .055
        # Deterministic, precomputed per-pixel phase: no per-frame random spawning.
        self._seed = np.mod(np.arange(560) * 2.39996323, 2*np.pi)
        self._pixels = np.zeros((560, 3))
        self._envelope = np.zeros(4)
        self._sample = (-1e9, np.zeros(4))
        self._pending_audio = np.zeros(4)
        self._pending_onset = (-1e9, 0.)
        self._rms_fast = 0.
        self._rms_baseline = 0.
        self._rms_onset_high = False
        self._frame_intervals = deque(maxlen=300)
        self._render_count = 0
        self._peak = .003 if self._config["music_mode"] else .025
        self._last_audio = monotonic()
        self._last_render = self._last_audio
        self._last_pulse = -1e9
        self._last_idle = -4.0
        self._age = 0.0
        self._flow = 0.0
        self._previous_level = 0.0
        self._previous_bass = 0.0
        self._pulses = []
        self._rng = np.random.default_rng()
        self._wanderers = []
        self._next_wander = .15
        self._wander_layer = np.zeros((560, 3))
        self._segment_leds = np.asarray(led_order).reshape(40, 14)
        self._adjacency = [
            [(segment, b if a == node else a) for segment, (a, b)
             in enumerate(segmentConnections) if node in (a, b)]
            for node in range(25)
        ]
        self._palette = np.array([
            [255, 178, 40], [255, 220, 115], [255, 68, 16],
            [25, 235, 180], [52, 130, 255], [178, 62, 255],
        ], dtype=float)
        # Graph distances carry sap through junctions rather than unrelated strips.
        distances = np.full(25, np.inf)
        distances[24] = 0
        pending = [(0., 24)]
        while pending:
            distance, node = heapq.heappop(pending)
            if distance > distances[node]:
                continue
            for segment, other in self._adjacency[node]:
                cost = 1.0 if self._branch[self._segment_leds[segment]].mean() else 2.3
                candidate = distance+cost
                if candidate < distances[other]:
                    distances[other] = candidate
                    heapq.heappush(pending, (candidate, other))
        self._sap_distance = np.zeros(560)
        for segment, (top, bottom) in enumerate(segmentConnections):
            fraction = (np.arange(14)+.5)/14
            cost = 1.0 if self._branch[self._segment_leds[segment]].mean() else 2.3
            self._sap_distance[self._segment_leds[segment]] = np.minimum(
                distances[bottom]+fraction*cost, distances[top]+(1-fraction)*cost)
        self._sap_mask = self._branch.copy()
        self._sap_mask[self._segment_leds[38:40].ravel()] = .65
        self._sap_length = float(self._sap_distance[self._sap_mask > 0].max())+.9
        period = self._sap_length/2
        self._sap_lut_x = np.linspace(0, period, 2049)
        self._sap_lut = np.zeros(2049)
        for offset in (-period, 0, period, 2*period, 3*period):
            behind = self._sap_lut_x+offset
            self._sap_lut += np.exp(-(behind/.52)**2)+.32*(
                np.exp(-np.maximum(behind, 0)/1.1)*(.5+.5*np.tanh(behind/.20)))
        self._sap_lut[-1] = self._sap_lut[0]
        self._sap_phase = 1.2
        self._slow_energy = 0.
        self._next_wisp = 2.5
        self._last_wisp = -10.
        self._event_count = 0
        self._note_events = deque()
        self._notes = []
        self._note_counts = np.zeros(3, dtype=int)
        self._note_last_at = -1e9
        self._note_queue_delays = deque(maxlen=120)
        self._note_origin_heights = [deque(maxlen=64) for _ in range(3)]
        self._band_fast = np.zeros(3)
        self._band_slow = np.zeros(3)
        self._band_high = np.zeros(3, dtype=bool)
        self._note_window = None
        self._note_layer = np.zeros((560, 3))
        self._note_weights = np.zeros(560)
        self._note_colors = np.array([[245, 48, 10], [245, 226, 190], [105, 172, 245]], dtype=float)
        self._note_routes = []

        def routes(node, path):
            options = [(segment, other) for segment, other in self._adjacency[node]
                       if segmentConnections[segment][1] == node
                       and self._sap_mask[self._segment_leds[segment]].mean() > 0]
            if not options:
                leds = np.concatenate(path)
                self._note_routes.append((leds, np.arange(len(leds), dtype=float)))
            for segment, other in options:
                routes(other, path+[self._segment_leds[segment]])

        routes(24, [])
        self._note_route_heights = [self._height[leds] for leds, _ in self._note_routes]
        self._note_route_tops = np.array([height.max() for height in self._note_route_heights])
        self._previous_note_route = -1

    def _queue_note(self, data, now, dt, rms, bands, level):
        """Detect short band attacks without waiting for the long analysis FFT."""
        if hasattr(data, "audio_sample"):
            pcm = data.audio_sample(raw=True)
            size = len(pcm)
            if size < 8:
                return
            if self._note_window is None or len(self._note_window) != size:
                self._note_window = np.hanning(size)
                frequencies = np.fft.rfftfreq(size, 1/MIC_RATE)
                self._note_frequencies = frequencies
                self._note_bins = [(frequencies >= low) & (frequencies < high)
                                   for low, high in ((40, 250), (250, 2500), (2500, 12000))]
                self._note_fft_scale = np.sqrt(2/(size*np.sum(self._note_window**2)))
            spectrum = np.abs(np.fft.rfft(np.asarray(pcm)*self._note_window))**2
            energy = np.array([np.sqrt(spectrum[index].sum()) for index in self._note_bins])*self._note_fft_scale
        else:
            # Numerical effect tests supply already-analyzed bands.
            energy = np.asarray(bands)*rms
        if rms <= 0:
            energy = np.zeros(3)
        self._band_fast += (energy-self._band_fast)*(1-np.exp(-dt/.010))
        self._band_slow += (energy-self._band_slow)*(1-np.exp(-dt/.18))
        above = self._band_fast > np.maximum(.00010, self._band_slow*1.65)
        attacks = above & ~self._band_high
        self._band_high |= above
        self._band_high &= self._band_fast >= np.maximum(.000065, self._band_slow*1.15)
        rms_attack = self._pending_onset[0] == now
        if ((attacks.any() or rms_attack) and now-self._note_last_at >= .075
                and self._config["audio_impact"] > 0):
            # Use the attack's spectrum, not stale smoothed bass from the last note.
            weights = energy*attacks if attacks.any() else energy
            if weights.sum() <= 1e-12:
                weights = np.array([1., .4, 0.])
            weights = weights/weights.sum()
            color = weights@self._note_colors
            band = int(weights.argmax())
            pitch = .5
            if hasattr(data, "audio_sample"):
                selected = self._note_bins[band]
                power = spectrum[selected]
                if power.sum() > 1e-12:
                    frequency = float(np.sum(power*self._note_frequencies[selected])/power.sum())
                    low, high = ((40,250),(250,2500),(2500,12000))[band]
                    pitch = float(np.clip(np.log(max(frequency,low)/low)/np.log(high/low),0,1))
            strength = min(1., (.48+.45*level)*self._config["audio_impact"])
            self._note_events.append((now, strength, color, band, pitch))
            self._note_last_at = now
        self._pending_onset = (-1e9, 0.)
        # These events have not appeared yet; a stalled renderer must not replay
        # obsolete attacks. Already-visible notes are never removed here.
        while self._note_events and now-self._note_events[0][0] > .3:
            self._note_events.popleft()

    def _spawn_note(self, strength, color, band, lag=0., pitch=.5):
        # Pitch places the source in a region, then a little spatial variation
        # distributes repeated notes across the connected branches.
        low, span = ((.035,.17),(.32,.24),(.66,.19))[band]
        target = low+span*pitch+float(self._rng.uniform(-.035,.035))
        candidates = np.flatnonzero(self._note_route_tops >= target+.075)
        if len(candidates) > 1:
            candidates = candidates[candidates != self._previous_note_route]
        route = int(self._rng.choice(candidates))
        self._previous_note_route = route
        leds, positions = self._note_routes[route]
        start = int(np.argmin(np.abs(self._note_route_heights[route]-target)))
        leds = leds[start:]
        positions = positions[:len(leds)]
        self._note_origin_heights[band].append(float(self._height[leds[0]]))
        velocity = (48+8*band)*self._config["flow_speed"]
        duration = (len(leds)+24)/velocity
        self._notes.append((self._age-lag, strength, color, band, leds, positions, velocity, duration))
        self._last_pulse = self._age
        self._event_count += 1
        self._note_counts[band] += 1

    def _render_notes(self):
        layer, weights = self._note_layer, self._note_weights
        layer.fill(0)
        weights.fill(0)
        alive = []
        for note in self._notes:
            birth, strength, color, band, leds, positions, velocity, duration = note
            age = self._age-birth
            if age >= duration:
                continue
            alive.append(note)
            behind = age*velocity-positions
            profile = np.exp(-np.maximum(behind, 0)/8)*np.exp(-np.minimum(behind, 0)**2/8)
            # Fade both ends: a new note never resets an existing note or the sap.
            profile *= min(1., (age+.006)/.020)*min(1., (duration-age)/.22)*strength
            layer[leds] += profile[:, None]*color
            weights[leds] += profile
        self._notes = alive
        alpha = 1-np.exp(-weights*1.8)
        self._pixels *= 1-alpha[:, None]
        self._pixels += (layer/np.maximum(weights, 1e-12)[:, None])*alpha[:, None]

    def _spawn_wanderer(self, node=None, strength=1.0, palette_index=None):
        if node is None:
            node = int(self._rng.choice([15, 20, 24, int(self._rng.integers(25))]))
        previous = -1
        visited = set()
        path = []
        for _ in range(int(self._rng.integers(5, 9))):
            options = [(segment, other) for segment, other in self._adjacency[node]
                       if other != previous and segment not in visited]
            if not options:
                break
            # Mostly climb the tree, with occasional unexpected side/down turns.
            upward = [(segment, other) for segment, other in options
                      if segmentConnections[segment][1] == node]
            choices = upward if upward and self._rng.random() < .65 else options
            segment, other = choices[int(self._rng.integers(len(choices)))]
            visited.add(segment)
            leds = self._segment_leds[segment]
            if segmentConnections[segment][0] == node:
                leds = leds[::-1]
            path.extend(leds)
            previous, node = node, other
        if not path:
            return
        if palette_index is None:
            colorful = self._rng.random() < self._config["color_variety"]
            palette_index = int(self._rng.integers(2, 6) if colorful else self._rng.integers(2))
        leds = np.asarray(path, dtype=np.intp)
        self._wanderers.append((self._age, leds, np.arange(len(leds)),
                                self._palette[palette_index],
                                float(self._rng.uniform(25, 42)), strength))
        self._wanderers = self._wanderers[-12:]

    def _render_wanderers(self, level, spawn=True):
        amount = self._config["wander_amount"]
        if amount <= 0:
            self._wanderers.clear()
            return
        if spawn and self._age >= self._next_wander:
            music = self._config["music_mode"]
            self._spawn_wanderer(strength=(.4+.6*level) if music else (.65+.35*level))
            audio_rate = .5 if self._config["calm_speech"] and not music else 2
            ambient_rate = .15+.35*amount if music else .4+amount
            rate = ambient_rate+audio_rate*level*self._config["audio_impact"]
            self._next_wander = self._age + float(self._rng.uniform(.55, 1.5))/rate
        layer = self._wander_layer
        layer.fill(0)
        alive = []
        for birth, leds, positions, color, speed, strength in self._wanderers:
            age = self._age-birth
            head = age*speed*self._config["flow_speed"]
            if head > len(leds)+35:
                continue
            alive.append((birth, leds, positions, color, speed, strength))
            behind = head-positions
            # Soft bright head and a longer fading tail, continuous across joints.
            profile = np.exp(-np.maximum(behind, 0)/9)
            profile *= np.exp(-np.minimum(behind, 0)**2/3)
            profile *= min(1, age/.09)*strength*amount
            tip = np.exp(-(behind/1.8)**2)*.22
            colors = (color[None, :]*(1-tip[:, None]) +
                      np.array([255, 236, 180])*tip[:, None])
            # Paths never repeat a segment, so fast indexed writes are safe.
            layer[leds] = np.maximum(layer[leds], profile[:, None]*colors)
        self._wanderers = alive
        alpha = np.clip(np.max(layer, axis=1)/255, 0, .92)
        self._pixels *= 1-alpha[:, None]
        self._pixels += layer

    def audio_data_updated(self, data):
        now = monotonic()
        dt = min(max(now - self._last_audio, 0), 1)
        self._last_audio = now
        # LedFx volume is 1 + dBFS/100. Recover linear amplitude before AGC,
        # so a steady quiet background cannot become a full-strength beat.
        volume = float(np.nan_to_num(data.volume(filtered=False), nan=0))
        rms = 10 ** ((np.clip(volume, 0, 1) - 1) * 5) if volume > 0 else 0
        music = self._config["music_mode"]
        self._input_rms = float(rms)
        living = self._config["living_tree"]
        rms = max(0, rms - (.00006 if living and music else (.0001 if music else .0007)))
        if living:
            # Detect dynamics before AGC/FFT smoothing. A loud voice must not
            # hide the attacks of quieter music for several seconds afterward.
            self._rms_fast += (rms-self._rms_fast)*(1-np.exp(-dt/.025))
            self._rms_baseline += (rms-self._rms_baseline)*(1-np.exp(-dt/.20))
            threshold = max(.00014, self._rms_baseline*1.65)
            if self._rms_fast > threshold and not self._rms_onset_high:
                strength = min(1., (self._rms_fast-self._rms_baseline)/max(.0002,self._rms_baseline))
                self._pending_onset = (now, strength)
                self._rms_onset_high = True
            elif self._rms_fast < max(.00010,self._rms_baseline*1.15):
                self._rms_onset_high = False
        self._peak = max((.0012 if living else .003) if music else .025, rms,
                         self._peak * np.exp(-dt/(2.5 if music else 6)))
        level = np.clip(rms * self._config["sensitivity"] / self._peak, 0, 1) ** (.55 if music else .7)
        low_power = data.beat_power if self._config["calm_speech"] and not music else data.lows_power
        bands = np.nan_to_num([low_power(filtered=False),
                               data.mids_power(filtered=False),
                               data.high_power(filtered=False)], nan=0, posinf=1, neginf=0)
        levels = np.r_[level, np.clip(bands, 0, 1) * min(1, level * 2.5)]
        self._sample = (now, levels)
        if living:
            self._queue_note(data, now, dt, rms, bands, level)
        # A short attack can fall between two LED frames. Preserve its peak
        # until the renderer consumes it instead of displaying only the last block.
        np.maximum(self._pending_audio, levels, out=self._pending_audio)

    def render(self):
        render_started = perf_counter()
        now = monotonic()
        elapsed = max(now - self._last_render, 0)
        if elapsed > 0:
            self._frame_intervals.append(elapsed)
        self._render_count += 1
        dt = min(elapsed, .25)
        self._last_render = now
        self._age += dt
        target = self._sample[1] if now - self._sample[0] < .3 else np.zeros(4)
        # Fast attack, soft release, in seconds rather than frames.
        speech = self._config["calm_speech"] and not self._config["music_mode"]
        living = self._config["living_tree"]
        if living and now-self._sample[0] < .3:
            target = np.maximum(target, self._pending_audio)
        self._pending_audio.fill(0)
        tau = np.where(target > self._envelope, .028 if living else (.08 if speech else .035),
                       .32 if living else (.45 if speech else .24))
        self._envelope += (target - self._envelope) * (1 - np.exp(-dt/tau))
        level, bass, mids, highs = self._envelope
        if living:
            self._render_living(dt, level, bass, mids, highs)
            self.pixels = self._pixels
            self._render_ms = (perf_counter()-render_started)*1000
            return
        impact = self._config["audio_impact"]
        speed = self._config["flow_speed"]
        self._flow += dt * speed * (.32 + .55*mids*impact)
        transient = (bass-self._previous_bass if speech else
                     max(level-self._previous_level, bass-self._previous_bass))
        bass_accent = not speech or (bass > .32 and bass > mids*1.3)
        # Detect against a slower baseline; works at both 21 and 60 FPS.
        self._previous_level += (level-self._previous_level) * (1-np.exp(-dt/.22))
        self._previous_bass += (bass-self._previous_bass) * (1-np.exp(-dt/.22))
        cooldown = .9 if speech else .22
        if transient > .1 and bass_accent and self._age-self._last_pulse > cooldown and impact > 0:
            self._pulses.append((self._age, min(1.0, (.35+level)*impact), level > .75))
            self._last_pulse = self._age
            if self._config["wander_amount"] > 0:
                dominant = int(np.argmax([bass, mids*3, highs*4]))
                origin = ([20, 15, 4][dominant] if self._config["music_mode"]
                          else int(self._rng.choice([15, 20, 8])))
                # Independent colors and routes fan out from a common junction.
                for _ in range(2 + int(level > .65 and not speech)):
                    palette_index = None
                    if self._config["music_mode"] and self._rng.random() < self._config["color_variety"]:
                        palette_index = int(self._rng.choice([[0, 2], [1, 3], [4, 5]][dominant]))
                    self._spawn_wanderer(origin, strength=.65+.35*level,
                                         palette_index=palette_index)
        if self._age-self._last_idle > 4:
            self._pulses.append((self._age, .23, False))
            self._last_idle = self._age
        self._pulses = [p for p in self._pulses[-8:] if (self._age-p[0])*speed < 3.8]

        breathe = .94 + .06*np.sin(self._age*1.2)
        flow = (.5+.5*np.cos(self._distance*19-self._flow*6)) ** 5
        branches = .15 + .85*self._branch
        glow = self._config["idle_glow"] * breathe * (
            .035 + .44*self._branch + .025*self._canopy + .10*flow*branches)
        if self._config["music_mode"]:
            # Leave headroom for beat accents instead of clipping the whole tree.
            glow += impact*level*(.025+.34*branches)
            glow += impact*bass*(1-self._height)*branches*.16
        else:
            glow += impact*level*(.03+.57*branches)
        # Deep amber roots and increasingly pale golden branches.
        hue = np.clip(self._height, 0, 1)
        self._pixels[:, 0] = glow*230
        self._pixels[:, 1] = glow*(115+85*hue)
        self._pixels[:, 2] = glow*(12+50*hue)

        wave = np.zeros(560)
        red_wave = np.zeros(560)
        for birth, strength, red in self._pulses:
            age = (self._age-birth)*speed
            ring = np.exp(-((self._distance-(age*.43-.12))/.075)**2)
            ring *= strength*(.28+.72*branches)
            wave += ring
            if red:
                red_wave += ring
        self._pixels += wave[:, None] * np.array([100, 77, 28])
        # Small moving points suggest golden leaves; highs brighten existing leaves.
        leaves = np.maximum(0, np.sin(self._seed+self._age*(1.1+highs*1.8))) ** 18
        leaves *= self._canopy*self._config["shimmer"]*(.18+highs*impact*.9)
        self._pixels += leaves[:, None]*np.array([130, 115, 56])
        heat = self._config["heat_amount"]*max(0, (level-.65)/.35)*impact
        heat_mask = np.clip(heat*(.25+.65*self._branch)+red_wave*.35*self._config["heat_amount"], 0, .85)
        self._pixels[:, 0] += heat_mask*48
        self._pixels[:, 1] *= 1-.72*heat_mask
        self._pixels[:, 2] *= 1-.8*heat_mask
        self._render_wanderers(level)
        if self._config["music_mode"]:
            # Compress only bright pixel peaks, preserving hue and musical contrast.
            peak = self._pixels.max(axis=1)
            shoulder = 210+40*(1-np.exp(-np.maximum(peak-210, 0)/40))
            scale = np.minimum(peak, shoulder)/np.maximum(peak, 1e-12)
            self._pixels *= scale[:, None]
        np.clip(self._pixels, 0, 255, out=self._pixels)
        self.pixels = self._pixels
        self._render_ms = (perf_counter()-render_started)*1000

    def _render_living(self, dt, level, bass, mids, highs):
        """Continuous sap underneath independent, overlapping colored notes."""
        impact = self._config["audio_impact"]
        speed = self._config["flow_speed"]
        mask = self._sap_mask
        self._slow_energy += (level-self._slow_energy)*(1-np.exp(-dt/.42))
        self._sap_phase += dt*speed*(1.35+.22*mids*impact)
        while self._note_events:
            timestamp, strength, color, band, pitch = self._note_events.popleft()
            lag = max(0, self._last_render-timestamp)
            if lag < .3:
                self._note_queue_delays.append(lag*1000)
                self._spawn_note(strength, color, band, min(.04, lag), pitch)
        if (self._config["wander_amount"] > 0 and self._age >= self._next_wisp
                and len(self._wanderers) < 2):
            self._spawn_wanderer(20, strength=.55, palette_index=1)
            self._next_wisp = self._age+float(self._rng.uniform(8, 13))

        # Two broad fronts are always advancing, even without any audio device.
        # Repeat a smooth kernel in space. Wrapping the head used to abruptly
        # remove its canopy tail and reset the roots every few seconds.
        period = self._sap_length/2
        phase = np.remainder(self._sap_phase-.45-self._sap_distance, period)
        # The continuous profile is precomputed once: no exponentials or
        # temporary wave layers for each front on every frame.
        sap = np.interp(phase, self._sap_lut_x, self._sap_lut)
        sap *= mask*self._config["ambient_flow"]
        breath = .97+.03*np.sin(self._age*.85)
        base = (.007+.20*mask)*self._config["idle_glow"]*breath
        # Every sound changes the existing branches immediately, including
        # voices and midrange notes that do not qualify as a bass beat.
        base *= 1+(.45*level+.18*self._slow_energy)*impact
        self._pixels[:] = base[:, None]*np.array([240, 140, 22])
        self._pixels += (sap*(1+.28*level*impact))[:, None]*np.array([154, 111, 28])

        self._render_notes()
        # Treble is a gentle canopy shimmer, not a separate field of flashes.
        leaves = (.5+.5*np.sin(self._seed+self._age*.8))**4
        leaves *= self._canopy*mask*self._config["shimmer"]*(.045+.25*highs*impact)
        self._pixels += leaves[:, None]*np.array([100, 87, 30])
        root_heat = (self._config["heat_amount"]*max(0, level-.75)
                     *(1-np.exp(-self._note_weights))*(1-self._height))
        self._pixels[:, 0] += root_heat*35
        self._pixels[:, 1] *= 1-root_heat*.35
        self._render_wanderers(level, spawn=False)

        # Preserve headroom and contrast under the controller's existing power limit.
        peak = self._pixels.max(axis=1)
        shoulder = 205+40*(1-np.exp(-np.maximum(peak-205, 0)/40))
        self._pixels *= (np.minimum(peak, shoulder)/np.maximum(peak, 1e-12))[:, None]
        np.clip(self._pixels, 0, 255, out=self._pixels)
