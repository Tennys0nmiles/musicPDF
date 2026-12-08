"""Playing a score: our own sequencer and piano synthesizer, written to a WAV file.

Sequencer: the bars in playing order (repeats and first/second endings), each note's start
and length in seconds from the tempo marks (120 per quarter if there are none), tied notes
joined, grace notes just before their main note, loudness from the dynamics (p, mf, f...).

Piano: each key is a sum of partials (overtones) whose frequencies stretch slightly above
whole multiples, as a real string's do; each partial dies away in two stages (a quick drop,
then a long ring), higher ones faster; two slightly detuned strings per partial give the
slow beating of a piano's unison; a short noisy knock is the hammer. A note's end lifts
off the damper: it fades out in a fraction of a second.
"""
import io, math, wave
from fractions import Fraction

import numpy as np

from engraver import model

RATE = 22050
MAX_RING = 6.0          # seconds a key's sound is computed for
DYNAMICS = {"ppp": 0.2, "pp": 0.3, "p": 0.42, "mp": 0.55, "mf": 0.66, "f": 0.8, "ff": 0.92, "fff": 1.0,
            "sf": 0.9, "sfz": 0.9, "fz": 0.9, "fp": 0.8, "rfz": 0.85}


# ------------------------------------------------------------------ sequencer

def playing_order(measures: list[model.Measure]) -> list[int]:
    """Bar indices in the order they are played: repeated sections twice (or as often as
    marked), first and second endings on their own passes."""
    endings: list[set[int] | None] = []
    cur = None
    for m in measures:
        if m.ending:
            cur = {int(x) for x in m.ending[0].replace(" ", "").split(",") if x.isdigit()} or {1}
        endings.append(cur)
        if m.ending_stop:
            cur = None
    order, i, start, passes = [], 0, 0, {}
    guard = 0
    while i < len(measures) and guard < 20 * len(measures) + 100:
        guard += 1
        m = measures[i]
        if m.repeat_start and passes.get(("start", i)) is None:
            start = i
            passes[("start", i)] = True
        n = passes.get(start, 0) + 1          # which time through this section
        if endings[i] is not None and n not in endings[i]:
            i += 1
            continue
        order.append(i)
        if m.repeat_end:
            done = passes.get(start, 0)
            if done + 1 < m.repeat_times:
                passes[start] = done + 1
                i = start
                continue
            passes[start] = 0
            passes.pop(("start", start), None)
            start = i + 1
        i += 1
    return order


def notes(score: model.Score) -> list[tuple[float, float, int, float]]:
    """(start s, length s, MIDI key, loudness 0..1) of every note as played."""
    nbars = max((len(p.measures) for p in score.parts), default=0)
    if not nbars:
        return []
    lengths = []
    for b in range(nbars):
        ms = [p.measures[b] for p in score.parts if b < len(p.measures)]
        length = max((m.length for m in ms), default=Fraction(0))
        if not length:
            t = next((m.time for p in score.parts for m in p.measures[:b + 1][::-1] if m.time), (4, 4))
            length = Fraction(4 * t[0], t[1])
        lengths.append(length)
    order = playing_order(score.parts[0].measures)
    # Tempo changes, by bar and time in the bar (quarters per minute).
    tempos: dict[int, list[tuple[Fraction, float]]] = {}
    for p in score.parts:
        for b, m in enumerate(p.measures):
            for d in m.directions:
                if d.sound_tempo:
                    tempos.setdefault(b, []).append((d.onset, d.sound_tempo))
                elif d.kind == "tempo" and d.text.replace(".", "").isdigit():
                    unit = model.TYPES.get(d.value[0], 1) * (2 - Fraction(1, 2 ** d.value[1]))
                    tempos.setdefault(b, []).append((d.onset, float(d.text) * float(unit)))
            if m.sound_tempo and not any(t for t in tempos.get(b, [])):
                tempos.setdefault(b, []).append((Fraction(0), m.sound_tempo))
    for b in tempos:
        tempos[b].sort()

    # Fermatas: the time under one is held, played at half speed.
    holds: dict[int, list[tuple[Fraction, Fraction]]] = {}
    for p in score.parts:
        for b, m in enumerate(p.measures):
            for e in m.events:
                if "fermata" in e.articulations and e.duration:
                    holds.setdefault(b, []).append((e.onset, min(e.onset + e.duration, lengths[b])))

    # Seconds at the start of each played bar, and a clock within it: pieces of the bar
    # (from quarter, seconds there, quarters per minute).
    qpm = 120.0
    clocks = []
    t = 0.0
    for b in order:
        marks = {Fraction(0), lengths[b]} | {o for o, _ in tempos.get(b, [])} | \
            {x for span in holds.get(b, []) for x in span}
        segs, sec = [], t
        points = sorted(x for x in marks if 0 <= x <= lengths[b])
        for o, nxt in zip(points, points[1:] + [None]):
            for to, v in tempos.get(b, []):
                if to <= o:
                    qpm = v
            speed = qpm / (2 if any(a <= o < z for a, z in holds.get(b, [])) else 1)
            segs.append((o, sec, speed))
            if nxt is not None:
                sec += float(nxt - o) * 60 / speed
        clocks.append(segs)
        t = sec

    def at(k: int, q: Fraction) -> float:
        seg = [s for s in clocks[k] if s[0] <= q][-1] if any(s[0] <= q for s in clocks[k]) else clocks[k][0]
        return seg[1] + float(q - seg[0]) * 60 / seg[2]

    out: list[list] = []
    for p in score.parts:
        loud = 0.66
        dyn_by_bar = {b: sorted((d.onset, DYNAMICS.get(d.text, None)) for d in m.directions
                                if d.kind == "dynamics" and DYNAMICS.get(d.text))
                      for b, m in enumerate(p.measures)}
        open_ties: dict[int, list] = {}
        for k, b in enumerate(order):
            if b >= len(p.measures):
                continue
            m = p.measures[b]
            dyn = dyn_by_bar.get(b, [])
            graces: dict[tuple, int] = {}
            for e in sorted(m.events, key=lambda e: (e.onset, not e.grace)):
                if e.rest or e.cue:
                    continue
                for o, v in dyn:
                    if o <= e.onset:
                        loud = v
                start = at(k, e.onset)
                if e.grace:
                    key = (e.staff, e.voice, e.onset)
                    graces[key] = graces.get(key, 0) + 1
                    length = 0.07
                    start -= 0.07 * graces[key]
                    end = start + length
                else:
                    end = at(k, min(e.onset + e.duration, lengths[b])) if e.onset + e.duration <= lengths[b] \
                        else at(k, lengths[b]) + float(e.onset + e.duration - lengths[b]) * 60 / clocks[k][-1][2]
                for n in e.notes:
                    midi = n.pitch.midi
                    if n.tie_stop and midi in open_ties:
                        note = open_ties[midi]
                        note[1] = max(note[1], end - note[0])
                        if not n.tie_start:
                            del open_ties[midi]
                        continue
                    note = [max(0.0, start), max(0.05, end - start), midi, loud]
                    out.append(note)
                    if n.tie_start:
                        open_ties[midi] = note
    out.sort(key=lambda n: n[0])
    return [tuple(n) for n in out]


# ------------------------------------------------------------------ piano

_tones: dict[int, np.ndarray] = {}


def _tone(midi: int) -> np.ndarray:
    """One key struck at full strength, ringing for MAX_RING seconds."""
    if midi in _tones:
        return _tones[midi]
    f0 = 440.0 * 2 ** ((midi - 69) / 12)
    t = np.arange(int(MAX_RING * RATE)) / RATE
    rng = np.random.default_rng(midi)
    # How long the sound rings: long in the bass, short in the treble.
    ring = float(np.clip(9.0 * 2 ** (-(midi - 36) / 17), 0.6, 12.0))
    inharm = 0.00008 * 2 ** ((midi - 48) / 14)
    sig = np.zeros_like(t)
    for k in range(1, 40):
        fk = k * f0 * math.sqrt(1 + inharm * k * k)
        if fk > RATE * 0.45:
            break
        hammer = abs(math.sin(math.pi * k * 0.12)) + 0.08      # struck near one end
        amp = hammer / k ** 1.15 * (1.0 if fk < 3000 else 3000 / fk)
        slow = ring / (1 + 0.35 * (k - 1)) / (1 + fk / 4000)
        fast = slow * 0.12
        env = 0.65 * np.exp(-t / fast) + 0.35 * np.exp(-t / slow)
        detune = 0.0008 * (0.5 + rng.random())                  # two strings, slightly apart
        phase = rng.random() * 2 * math.pi
        sig += amp * env * (np.cos(2 * math.pi * fk * (1 - detune) * t + phase) +
                            np.cos(2 * math.pi * fk * (1 + detune) * t + phase * 1.3)) / 2
    # The hammer's knock: a short burst of low noise.
    n = int(0.025 * RATE)
    knock = rng.standard_normal(n) * np.exp(-np.arange(n) / (0.004 * RATE))
    knock = np.convolve(knock, np.ones(6) / 6, mode="same") * 0.15 * min(1.0, 220 / f0 + 0.2)
    sig[:n] += knock
    sig *= 1 - np.exp(-t / 0.0015)                              # no click at the start
    sig /= max(1e-9, np.abs(sig[: int(0.2 * RATE)]).max())
    _tones[midi] = sig.astype(np.float32)
    return _tones[midi]


def render(score: model.Score) -> np.ndarray:
    """The score played on the piano: mono samples at RATE, -1..1."""
    ns = notes(score)
    if not ns:
        return np.zeros(RATE, dtype=np.float32)
    total = max(s + l for s, l, _, _ in ns) + 1.5
    mix = np.zeros(int(total * RATE) + 1, dtype=np.float32)
    release = 0.25
    fade = np.exp(-np.arange(int(release * RATE)) / (0.06 * RATE)).astype(np.float32)
    for start, length, midi, loud in ns:
        midi = int(np.clip(midi, 21, 108))
        tone = _tone(midi)
        held = min(int(length * RATE), len(tone))
        a = int(start * RATE)
        body = tone[:held]
        tail = tone[held:held + len(fade)] * fade[: max(0, min(len(fade), len(tone) - held))]
        seg = np.concatenate([body, tail]) * (0.25 + 0.75 * loud) ** 1.5
        end = min(len(mix), a + len(seg))
        mix[a:end] += seg[: end - a]
    peak = float(np.abs(mix).max()) or 1.0
    mix = np.tanh(mix / peak * 1.2) / math.tanh(1.2) * 0.9      # loud chords stay clean
    return mix


def wav(samples: np.ndarray) -> bytes:
    data = (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(data)
    return buf.getvalue()
