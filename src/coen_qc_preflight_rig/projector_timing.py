"""The dome projector's timing as a closed loop (Pip, 13 Dec 2026): the sync square is drawn white or black on each
rendered frame in a known pattern, and the photodiode under it says which frames reached the screen and when.

Why a closed loop: BLUE-OPTO-2's display is 1920x1080 at 240 Hz, yet its photodiode has always shown a 120 Hz light
cycle (the DLP's flash pattern: 1 or 3 pulses each 8.33 ms, by dome). The light's cycle says nothing about the
picture rate, so the light is read back against what was drawn instead.

What the photodiode can measure: each pulse is a sample of the picture at that instant (a lit square gives the pulse,
a black one none), so a light cycle of 120 Hz samples the picture at its pulses' phases. With 1 pulse a cycle it sees
one 240 Hz frame in two, always of the same parity; with pulses in both halves of the cycle it sees every frame. A
pattern held for runs of frames, or flipped every frame in a fixed rhythm, aliases against that sampling (every 2nd
frame flipped looks steady to a 1-pulse dome). So the pattern is a pseudo-random bit per frame (an m-sequence,
ProjectorCode in src\\Extensions\\Preflight.cs): at the right delay every sample matches its frame, a frame off
either way matches about half, and a frame lost or shown twice on the way to the screen shifts every later frame by
one, so the samples after it match about half. Read with one pulse a cycle it proves no frame missing or doubled
(either flips the parity seen); a projector that shows only every other frame of a 240 Hz input is seen only with
pulses in both halves of the cycle, and the line says when only one frame in two was seen.

The lines, each {ok, why, numbers}:
1. display: the projector's mode as Windows has it, read by app-rig-control (its displays.reading) and written beside
   the raw rows (`<raw stem>-Display.json`); the pre-check that names the cause when the loop fails.
2. bonsai: the render loop's frames (rate, and frames missed against `renderHz` over the span).
3. photodiode: the pattern read back (`fault` names why it failed: no line, no pattern, no light, no cycle, no
   square, dark, mismatch): each pulse slot of the light (learnt from the white lead before the pattern)
   lit or dark against the frame drawn `delay` earlier, at the delay that matches best (a pulse phase lit throughout
   the pattern never sees the square and is dropped, `blindPulses`; every phase so: "no square"); each of `windows`
   stretches read at its own delay, `minWindowMatch` in a stretch, `minMatch` over those that match and at least half
   matching; a stretch matching at no delay, or a frame off its neighbour's delay, is a frame lost or doubled midway
   (`slips`, `maxSlips` accepted: Pip, 14 Dec 2026, "accept a few frames repeated").
4. light: the render to light delay, from a frame's render (its Harp stamp, on the frames' fitted vsync grid) to its
   light at the photodiode: the middle of the delays a stretch's samples agree with, its median over the matching
   stretches held to `maxRenderToLightMs`.

The recording (`<raw stem>-ProjectorTiming.csv`): `kind,harpTime,value,frame` rows, `frame` (lib-coen-rigs'
ProjectorFrames rows from the pattern's first frame: value 1 white, 0 black; frame its frameNumber) and `photodiode`
(register 32, DigitalInputState, as the board sent it). Rows of frames drawn just before the pattern can come first,
black (SyncSquare's level before Go); `read` drops them, as the pattern starts white.
Standard library only.
"""

import bisect
import csv
import json
import statistics
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

DI_LINES = ("DIPort0", "DIPort1", "DIPort2", "DI3")  # DigitalInputState's (register 32) bits, in order
BOARD = "BehaviorBoard-Main"  # the board ProjectorTiming records (its .Data)
LONGEST_CYCLE_S = 0.034  # the light's pattern repeats within this (3 cycles of 120 Hz: 25 ms)
SHORTEST_CYCLE_S = 0.0015
STEP_S = 0.0001  # the delays tried
BLIND_SHARE = 0.9  # a pulse phase lit in this share of its slots over the half-black pattern does not see the square
MIN_LEAD_PULSES = 12  # learn_light's fewest edges: fewer while the square is white is no light on white


def recording_path(raw: Path) -> Path:
    """Where ProjectorTiming in src\\dome.bonsai writes its rows: beside the raw rows."""
    return Path(raw).with_name(f"{Path(raw).stem}-ProjectorTiming.csv")


def display_path(raw: Path) -> Path:
    """Where app-rig-control writes the projector's display mode (its displays.reading) before it runs the judge."""
    return Path(raw).with_name(f"{Path(raw).stem}-Display.json")


@dataclass
class Recording:
    frames: list[tuple[float, int, int]]  # each frame drawn from the pattern's first: Harp s, its number, 1 white or 0 black
    di: list[tuple[float, int]]  # each DigitalInputState event: Harp s, the inputs' bits


def read(path: Path) -> Recording:
    frames, di = [], []
    with open(path, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            t, value = float(row["harpTime"]), int(float(row["value"]))
            if row["kind"] == "frame":
                frames.append((t, int(row["frame"]), value))
            elif row["kind"] == "photodiode":
                di.append((t, value))
    frames.sort(key=lambda f: f[1])
    start = next((i for i, (_, _, white) in enumerate(frames) if white), len(frames))  # the white lead's first frame
    return Recording(frames[start:], sorted(di))


def photodiode_bit(rig) -> int | None:
    """The DigitalInputState bit of the line rig.yml's wiring names Photodiode on BehaviorBoard-Main (lib's
    photodiode_lines); None without one there, or on a line register 32 does not carry (DIO0 to DIO2)."""
    line = rig.photodiode_lines().get(BOARD)
    return DI_LINES.index(line) if line in DI_LINES else None


def rising_edges(di: list[tuple[float, int]], bit: int) -> list[float]:
    """The times the line went high: an event with the bit set after one without it (the first event is no edge)."""
    mask = 1 << bit
    return [t for (_, a), (t, b) in pairwise(di) if not a & mask and b & mask]


def _fit(xs: list[float], ys: list[float]) -> tuple[float, float]:
    """y = a + b x by least squares."""
    mx, my = statistics.fmean(xs), statistics.fmean(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx if sxx else 0.0
    return my - b * mx, b


def frame_grid(times: list[float], hz: float) -> list[float]:
    """Each frame on the display's vsync grid: its slot (n, a whole number of 1/hz from the first) fitted as
    a + b n, so render jitter leaves the grid alone and a vsync Bonsai missed leaves its slot empty (the frame
    before held on screen for two)."""
    if len(times) < 2:
        return list(times)
    b = 1 / hz
    a = times[0] + b * statistics.median((t - times[0]) / b - round((t - times[0]) / b) for t in times)
    for _ in range(3):
        slots = [round((t - a) / b) for t in times]
        a, b = _fit(slots, times)
    return [a + b * n for n in slots]


def _near(edges: list[float], t: float, tol: float) -> float | None:
    i = bisect.bisect_left(edges, t - tol)
    return edges[i] if i < len(edges) and edges[i] <= t + tol else None


@dataclass
class Light:
    """The light's pulses: a pattern of phases repeating every `period` s from `anchor`."""
    anchor: float
    period: float
    phases: list[float]

    @property
    def per_cycle_hz(self) -> float:
        return 1 / self.period


def learn_light(edges: list[float], tol: float) -> Light | None:
    """The light's pattern from edges while the square is white: the shortest lag at which 90% of edges have another
    (1 pulse a cycle: the cycle; 3 a cycle in a pattern repeating every 3: 25 ms), refined over the longest span,
    and the phases within it that most repeats hold. None with too few edges or no lag shared."""
    if len(edges) < MIN_LEAD_PULSES:
        return None
    lags = sorted({round(b - a, 4) for i, a in enumerate(edges[:6]) for b in edges[i + 1:i + 40]})
    period, tight = None, tol / 2
    for lag in (x for x in lags if SHORTEST_CYCLE_S <= x <= LONGEST_CYCLE_S):
        heads = [e for e in edges if e + lag <= edges[-1] + tight]
        partners = [p - e for e in heads if (p := _near(edges, e + lag, tight)) is not None]
        if len(heads) >= 6 and len(partners) >= 0.9 * len(heads):
            period = statistics.median(partners)
            break
    if period is None:
        return None
    m = 2  # refined over ever longer spans, each halving the error of Harp's 32 us timestamp steps
    while m * period <= 0.8 * (edges[-1] - edges[0]):
        far = [(p - e) / m for e in edges if (p := _near(edges, e + m * period, tight)) is not None]
        if len(far) < 3:
            break
        period = statistics.fmean(far)
        m *= 2
    anchor = edges[0]
    phases = sorted((e - anchor) % period for e in edges)
    phases = [p - period if p > period - tol else p for p in phases]
    clusters: list[list[float]] = []
    for p in sorted(phases):
        if clusters and p - clusters[-1][-1] <= tol:
            clusters[-1].append(p)
        else:
            clusters.append([p])
    repeats = (edges[-1] - edges[0]) / period
    kept = [statistics.median(c) for c in clusters if len(c) >= 0.5 * repeats]
    return Light(anchor, period, kept) if kept else None


def slot_times(light: Light, start: float, end: float) -> list[tuple[float, int]]:
    """Each pulse slot from start to end: its time and its index (repeat x phases + phase)."""
    out = []
    k = int((start - light.anchor) // light.period) - 1
    while (base := light.anchor + k * light.period) <= end + light.period:
        for j, phase in enumerate(light.phases):
            if start <= base + phase <= end:
                out.append((base + phase, k * len(light.phases) + j))
        k += 1
    return out


def fit_light(light: Light, edges: list[float], tol: float) -> Light:
    """The pattern refitted to every edge on it (anchor and period by least squares), so it holds past the lead."""
    for _ in range(2):
        ks, ts = [], []
        for e in edges:
            k = round((e - light.anchor - light.phases[0]) / light.period)
            for kk in (k - 1, k, k + 1):
                for phase in light.phases:
                    if abs(light.anchor + kk * light.period + phase - e) <= tol:
                        ks.append(kk)
                        ts.append(e - phase)
        if len(ks) >= 2:
            a, b = _fit(ks, ts)
            light = Light(a, b, light.phases)
    return light


def samples(light: Light, edges: list[float], start: float, end: float, tol: float) -> list[tuple[float, bool]]:
    """Each pulse slot from start to end, lit when an edge is within tol of it."""
    return [(s, _near(edges, s, tol) is not None) for s, _ in slot_times(light, start, end)]


def sighted_phases(light: Light, edges: list[float], span: tuple[float, float], tol: float) -> list[int]:
    """The phases whose pulses see the square: all but those lit in at least BLIND_SHARE of their slots over the
    pattern. GREEN-DOME-1 (13 Dec 2026) gives 3 pulses a 120 Hz cycle and its third is lit throughout, so it never
    sees the square; counted, it held the match near 85%. The pattern is half black, so a phase that sees it is lit
    in about half its slots (8 standard deviations from 90% over a pattern's ~85 slots) and one lit in 90% can match
    it in 60% at best: dropping it loses no evidence. Every phase samples the same picture, so a frame lost or doubled
    still fails the match on the phases kept, and a picture stuck white leaves every phase blind. Empty when every
    phase is blind (a stray missed pulse aside): the photodiode does not see the square."""
    lit, count = [0] * len(light.phases), [0] * len(light.phases)
    for t, idx in slot_times(light, *span):
        j = idx % len(light.phases)
        count[j] += 1
        lit[j] += _near(edges, t, tol) is not None
    return [j for j in range(len(light.phases)) if not count[j] or lit[j] < BLIND_SHARE * count[j]]


@dataclass
class Readback:
    delays_ms: list[float]  # the delays tried
    matched: list[int]  # samples matching at each delay
    counted: list[int]  # samples inside the pattern at each delay
    window_matched: list[list[int]]  # the same per window
    window_counted: list[list[int]]
    sampled: list[set[int]]  # the frames the samples saw at each delay (numbers from Go)


def read_back(slots: list[tuple[float, bool]], grid: list[float], frames: list[int], white: list[int],
              first: int, last: int, windows: int, search_s: float) -> Readback:
    """At each delay, each slot's sample (lit or dark) against the frame drawn that long before it (the frame whose
    grid time plus the delay is the last at or before the slot), counted only where that frame is in the pattern
    (frames first to last)."""
    lo, hi = grid[first], grid[last]
    edges_w = [lo + (hi - lo) * (w + 1) / windows for w in range(windows)]
    out = Readback([], [], [], [[] for _ in range(windows)], [[] for _ in range(windows)], [])
    steps = int(round(search_s / STEP_S))
    for step in range(steps + 1):
        delay = step * STEP_S
        m = c = 0
        wm, wc, seen = [0] * windows, [0] * windows, set()
        for s, lit in slots:
            i = bisect.bisect_right(grid, s - delay) - 1
            if i < first or i > last:
                continue
            w = min(bisect.bisect_left(edges_w, grid[i]), windows - 1)
            c += 1
            wc[w] += 1
            seen.add(frames[i])
            if lit == bool(white[i]):
                m += 1
                wm[w] += 1
        out.delays_ms.append(delay * 1000)
        out.matched.append(m)
        out.counted.append(c)
        for w in range(windows):
            out.window_matched[w].append(wm[w])
            out.window_counted[w].append(wc[w])
        out.sampled.append(seen)
    return out


def plateau(matched: list[int], counted: list[int]) -> tuple[int, int, float]:
    """The run of delays round the best match (within 0.2% of it): its first and last index and the best share."""
    shares = [m / c if c else 0.0 for m, c in zip(matched, counted)]
    best = max(shares)
    i = shares.index(best)
    a = b = i
    while a > 0 and shares[a - 1] >= best - 0.002:
        a -= 1
    while b < len(shares) - 1 and shares[b + 1] >= best - 0.002:
        b += 1
    return a, b, best


# The Virtual Rig's display reading (app-rig-control writes state "simulated" there): its four lines left unmeasured
VIRTUAL = "not measured on the Virtual Rig"
KEYS = ("display", "bonsai", "photodiode", "light")


def _line(ok, why: str = "", **numbers) -> dict:
    return {"ok": ok, "why": why, **numbers}


def display_line(raw: Path, limits: dict) -> dict:
    """Windows' mode for the projector, as app-rig-control read it (its displays.reading: state, mode, expected, why)."""
    path = display_path(raw)
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _line(False, f"the projector's display mode was not read: app-rig-control writes it as {path.name}",
                     state="unread", mode="")
    age = (Path(raw).stat().st_mtime - path.stat().st_mtime) / 60
    if age > limits["maxRecordingAgeMinutes"]:
        return _line(False, f"the display mode was read for an earlier run: {age:.0f} min older than the raw rows",
                     state="unread", mode="")
    state, mode = str(found.get("state") or "unread"), str(found.get("mode") or "")
    why = "" if state == "ok" else str(found.get("why") or f"the projector's display is {state}")
    return _line(state == "ok", why, state=state, mode=mode, expected=str(found.get("expected") or ""))


def bonsai_line(rec: Recording, limits: dict) -> dict:
    hz = limits["renderHz"]
    times = [t for t, _, _ in rec.frames]
    if len(times) < 2:
        return _line(False, f"{len(times)} frames drawn while the pattern ran", framesPerSecond=0.0, dropped=None,
                     renderHz=hz)
    span = times[-1] - times[0]
    rate = (len(times) - 1) / span if span > 0 else 0.0
    dropped = max(0, round(span * hz) - (len(times) - 1))
    whys = ([f"{rate:.1f} frames/s, {limits['minFrameRate']} needed"] if rate < limits["minFrameRate"] else []) + \
           ([f"{dropped} frames dropped in {span:.1f} s, {limits['maxDroppedFrames']} at most"]
            if dropped > limits["maxDroppedFrames"] else [])
    return _line(not whys, "; ".join(whys), framesPerSecond=round(rate, 1), dropped=dropped, seconds=round(span, 1),
                 renderHz=hz)


LEVEL_MIN_SHARE = 0.65  # a line high this much more (or less) while the square is black than white is a level sensor


def level_lines(rec: Recording, bit: int, limits: dict, first: int, last: int, grid: list[float]) -> tuple[dict, dict] | None:
    """A photodiode whose line is a level, not the DLP's pulses (GREEN-DOME-2, 14 Dec 2026: its module holds the line
    high while the square is black and low while it is white): its level read at each frame's middle on screen against
    the frame's colour, each stretch at its own delay, as loop_lines reads pulses. None when the line does not follow
    the square either way."""
    mask = 1 << bit
    times = [t for t, _ in rec.di]
    levels = [bool(v & mask) for _, v in rec.di]
    if len(times) < 2:
        return None
    hz, search, windows = limits["renderHz"], limits["searchMs"] / 1000, limits["windows"]
    frames = list(range(first, last + 1))
    white = [bool(rec.frames[i][2]) for i in frames]
    bounds = [first + (last - first + 1) * w // windows for w in range(windows + 1)]
    steps = int(round(search / STEP_S))
    hits = [[0] * (steps + 1) for _ in range(windows)]  # level == white, per window and delay
    counts = [0] * windows
    for w in range(windows):
        counts[w] = bounds[w + 1] - bounds[w]
    for step in range(steps + 1):
        d = step * STEP_S + 0.5 / hz
        for k, i in enumerate(frames):
            j = bisect.bisect_right(times, grid[i] + d) - 1
            if j >= 0 and levels[j] == white[k]:
                w = min((i - first) * windows // (last - first + 1), windows - 1)
                hits[w][step] += 1
    total = [sum(h[s] for h in hits) for s in range(steps + 1)]
    n = len(frames)
    direct, inverse = max(total), n - min(total)
    inverted = inverse > direct
    if max(direct, inverse) < LEVEL_MIN_SHARE * n:
        return None
    if inverted:
        hits = [[counts[w] - x for x in h] for w, h in enumerate(hits)]
    own = []
    for w in range(windows):
        c = [counts[w]] * (steps + 1)
        wa, wb, s = plateau(hits[w], c)
        own.append((s, (wa + wb) / 2 * STEP_S * 1000 + 500 / hz, wa * STEP_S * 1000 + 500 / hz,
                    wb * STEP_S * 1000 + 500 / hz))
    good = [o for o in own if o[0] >= limits["minWindowMatch"]]
    if len(good) * 2 < len(own):  # not a level that follows the square: the pulse reading says why
        return None
    slips = len(own) - len(good) + sum(abs(y[1] - x[1]) > 500 / hz for x, y in pairwise(own)
                                       if x[0] >= limits["minWindowMatch"] and y[0] >= limits["minWindowMatch"])
    share = statistics.fmean(o[0] for o in good) if good else 0.0
    numbers = {"sensor": "level, inverted" if inverted else "level", "windowMatch": [round(o[0], 3) for o in own],
               "slips": slips, "frames": n}
    whys = []
    if share < limits["minMatch"]:
        whys.append(f"the photodiode's level matched the frames drawn in {len(good)} of {len(own)} stretches of the "
                    f"pattern, {share:.0%} of their frames, {limits['minMatch']:.0%} needed: frames missing or doubled")
    elif slips > limits["maxSlips"]:
        whys.append(f"{slips} frames missing or doubled on the way to the screen, {limits['maxSlips']} at most")
    note = ("its photodiode gives a level, " + ("high on black (inverted), " if inverted else "")
            + "not the DLP's light pulses: read as a level; the lab's other domes' sensors give pulses")
    photodiode = _line(not whys, "; ".join(whys), fault="mismatch" if whys else "", note=note, **numbers)
    if whys:
        return photodiode, _line(None, "not measured: the pattern was not read back")
    mids = [o[1] for o in good]
    delay = statistics.median(mids)
    worst = limits["maxRenderToLightMs"]
    return photodiode, _line(delay <= worst, "" if delay <= worst else f"median {delay:.0f} ms, {worst} at most",
                             medianMs=round(delay, 1), earliestMs=round(min(o[2] for o in good), 1),
                             latestMs=round(max(o[3] for o in good), 1))


def loop_lines(rec: Recording, edges: list[float], limits: dict, bit: int | None = None) -> tuple[dict, dict]:
    """The photodiode's line (the pattern read back) and the light's (the render to light delay)."""
    unmeasured = _line(None, "not measured: the pattern was not read back")
    tol = limits["pulseToleranceMs"] / 1000
    black = [i for i, (_, _, w) in enumerate(rec.frames) if not w]
    if not black:
        return _line(False, "no frame of the pattern was drawn black", fault="no pattern"), unmeasured
    first, last = black[0], black[-1]
    if not edges:
        return _line(False, "no light pulses: the photodiode sees nothing", fault="no light", pulses=0), unmeasured
    grid = frame_grid([t for t, _, _ in rec.frames], limits["renderHz"])
    lead = [e for e in edges if grid[0] <= e < grid[first]]
    light = learn_light(lead, tol)
    if light is None and bit is not None and (level := level_lines(rec, bit, limits, first, last, grid)):
        return level  # a level sensor (GREEN-DOME-2's), read as a level
    if light is None and len(lead) < MIN_LEAD_PULSES:  # GREEN-DOME-2, 13 Dec 2026: pulses only on black frames
        later = sum(e >= grid[first] for e in edges)
        return _line(False, f"no light while the square was white before the pattern ({len(lead)} pulses), yet "
                            f"{later} once it began: the photodiode does not see the sync square's white; check it "
                            "sits under the square", fault="no light", pulses=len(edges)), unmeasured
    if light is None:
        return _line(False, f"{len(lead)} light pulses before the pattern, but no repeating light cycle in them",
                     fault="no cycle", pulses=len(edges)), unmeasured
    light = fit_light(light, edges, tol)
    search = limits["searchMs"] / 1000
    span = (grid[first], grid[last] + 1 / limits["renderHz"] + search)
    sighted = sighted_phases(light, edges, span, tol)
    numbers = {"pulses": len(edges), "pulsesPerPattern": len(light.phases), "patternMs": round(light.period * 1000, 2),
               "blindPulses": len(light.phases) - len(sighted)}
    if not sighted:
        dark = sum(not lit for _, lit in samples(light, edges, *span, tol))
        return _line(False, ("the light never went dark" if not dark else f"the light went dark at only {dark} pulses")
                     + " while the pattern ran: the photodiode does not see the sync square", fault="no square",
                     **numbers), unmeasured
    light = Light(light.anchor, light.period, [light.phases[j] for j in sighted])
    slots = samples(light, edges, *span, tol)
    inside = [lit for _, lit in slots]
    if not any(inside):
        return _line(False, "no light while the pattern ran: the projector or the photodiode went dark", fault="dark",
                     **numbers), \
            unmeasured
    windows = limits["windows"]
    rb = read_back(slots, grid, [n for _, n, _ in rec.frames], [w for _, _, w in rec.frames], first, last, windows,
                   search)
    a, b, share = plateau(rb.matched, rb.counted)
    best = (a + b) // 2
    every = len(rb.sampled[best]) / max(1, rec.frames[last][1] - rec.frames[first][1] + 1)
    per_window = [m[best] / c[best] if c[best] else 0.0 for m, c in zip(rb.window_matched, rb.window_counted)]
    # Each window at its own best delay (Pip, 14 Dec 2026: "accept a few frames repeated"): the projector's render at
    # TargetRenderFrequency 240 repeats or skips a frame on the way to the screen every few seconds, which moves the
    # delay by a frame from there on. A window that matches at no delay, or a delay a frame off its neighbour's, is a
    # slip; up to maxSlips pass, and the rest must match as a fixed delay would.
    own = []  # per window with samples: (share at its best delay, its middle delay in ms, matched, counted)
    for m, c in zip(rb.window_matched, rb.window_counted):
        if any(c):
            wa, wb, s = plateau(m, c)
            k = (wa + wb) // 2
            own.append((s, (rb.delays_ms[wa] + rb.delays_ms[wb]) / 2, m[k], c[k], rb.delays_ms[wa], rb.delays_ms[wb]))
    frame_ms = 1000 / limits["renderHz"]
    good = [o for o in own if o[0] >= limits["minWindowMatch"]]
    slips = len(own) - len(good) + sum(abs(y[1] - x[1]) > frame_ms / 2 for x, y in pairwise(own)
                                       if x[0] >= limits["minWindowMatch"] and y[0] >= limits["minWindowMatch"])
    good_share = sum(o[2] for o in good) / max(1, sum(o[3] for o in good))
    numbers |= {"matched": rb.matched[best], "samples": rb.counted[best], "windowMatch": [round(o[0], 3) for o in own],
                "slips": slips, "framesSeen": round(every, 2), "everyFrame": every >= 0.9}
    whys = []
    if len(good) * 2 < len(own) or good_share < limits["minMatch"]:
        whys.append(f"the light matched the frames drawn in {len(good)} of {len(own)} stretches of the pattern, "
                    f"{good_share:.0%} of their samples, {limits['minMatch']:.0%} needed: frames missing or doubled "
                    "on the way to the screen")
    elif slips > limits["maxSlips"]:
        whys.append(f"{slips} frames missing or doubled on the way to the screen, {limits['maxSlips']} at most")
    photodiode = _line(not whys, "; ".join(whys), fault="mismatch" if whys else "", **numbers)
    if whys:
        return photodiode, unmeasured
    mids = [o[1] for o in good]
    delay = statistics.median(mids)
    worst = limits["maxRenderToLightMs"]
    return photodiode, _line(delay <= worst, "" if delay <= worst else f"median {delay:.0f} ms, {worst} at most",
                             medianMs=round(delay, 1), earliestMs=round(min(o[4] for o in good), 1),
                             latestMs=round(max(o[5] for o in good), 1))


def judge(raw: Path, rig, limits: dict) -> dict:
    """The four lines, each {ok, why, its numbers}: display, bonsai, photodiode, light; ok None where a line could not
    be measured because an earlier one has nothing to give it (no recording, the pattern not read back)."""
    lines = {"display": display_line(raw, limits)}
    if lines["display"]["state"] == "simulated":  # app-rig-control's Virtual Rig: no projector, Bonsai or photodiode
        return {key: _line(None, VIRTUAL, state="simulated") for key in KEYS}
    path = recording_path(raw)
    age = (Path(raw).stat().st_mtime - path.stat().st_mtime) / 60 if path.is_file() else None
    if age is None or age > limits["maxRecordingAgeMinutes"]:
        why = (f"no timing recording beside the raw rows ({path.name}): the workflow's ProjectorTiming wrote nothing"
               if age is None else f"the timing recording is from an earlier run: {age:.0f} min older than the raw rows")
        lines.update(bonsai=_line(False, why), photodiode=_line(None, "not measured: no recording of this run"),
                     light=_line(None, "not measured: no recording of this run"))
        return lines
    rec = read(path)
    lines["bonsai"] = bonsai_line(rec, limits)
    bit = photodiode_bit(rig)
    if bit is None:
        lines["photodiode"] = _line(False, f"rig.yml's wiring names no Photodiode line on {BOARD}'s {', '.join(DI_LINES)}",
                                    fault="no line")
        lines["light"] = _line(None, "not measured: no photodiode")
        return lines
    lines["photodiode"], lines["light"] = loop_lines(rec, rising_edges(rec.di, bit), limits, bit)
    if lines["photodiode"]["ok"] is False and lines["display"]["ok"] is False and lines["display"]["mode"]:
        lines["photodiode"]["why"] += f" (the display runs at {lines['display']['mode']})"
    return lines


def verdict(lines: dict) -> str:
    """"" when every line passed, else each failed line's why, named by its layer."""
    names = {"display": "display", "bonsai": "Bonsai", "light": "render to light", "photodiode": "photodiode"}
    return "; ".join(f"{names[k]}: {v['why']}" for k, v in lines.items() if v["ok"] is False)
