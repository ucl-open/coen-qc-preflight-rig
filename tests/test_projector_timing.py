"""The projector's timing as a closed loop (Pip, 13 Dec 2026): synthetic frame logs and register-32 trains as
ProjectorTiming in src\\dome.bonsai writes them, the light a 120 Hz DLP cycle of 1 or 3 pulses whatever the frames."""

import bisect
import json
import random
from pathlib import Path

import pytest
import yaml

from coen_qc_preflight_rig import judge, rig
from coen_qc_preflight_rig import projector_timing as pt

FIXTURES = Path(__file__).parent / "fixtures"
THRESHOLDS = Path(__file__).parents[1] / "config" / "thresholds.yml"
LIMITS = yaml.safe_load(THRESHOLDS.read_text(encoding="utf-8"))["projectorTiming"]
GO = 1000.0  # Harp s
TICK = 32e-6  # a Harp timestamp's step
LEAD, CODE, TAIL = 120, 511, 120  # ProjectorCode's defaults: white, the pattern, white
# Domes with 3 pulses a cycle in a pattern that repeats every three cycles (25 ms), ms into each cycle
THREE = [(0.4, 2.9, 5.6), (1.1, 3.8, 6.3), (1.9, 4.6, 7.4)]


def code(n=CODE):
    """ProjectorCode's m-sequence: a 9-bit Fibonacci LFSR, taps 9 and 5, seeded 1 (1 white, 0 black)."""
    state, out = 1, []
    for _ in range(n):
        out.append(state & 1)
        state = (state >> 1) | ((((state >> 0) ^ (state >> 4)) & 1) << 8)
    return out


def colours():
    return [1] * LEAD + code() + [1] * TAIL


def recording(path, hz=240.0, latency_ms=18.0, per_cycle=1, light_hz=120.0, offset_ms=1.3, picture="every",
              slip=None, seen=True, edges=None, jitter_ms=0.3, missed_vsyncs=(), pattern=THREE, seed=0,
              blind=(), inverted=False, level=None):
    """A ProjectorTiming file. Frames: frame k drawn on vsync slot n (one slot a frame, but `missed_vsyncs` skipped,
    the frame before held), stamped 2 ms before its vsync with `jitter_ms`; on screen `latency_ms` after its stamp.
    `picture`: "every" frame shown, or "half" (each even frame shown for two, a 120 Hz picture from a 240 Hz input).
    `slip`: ("drop", k) frame k never shown, or ("double", k) frame k shown twice, each later frame a slot late or
    early. The light: pulses each 1/light_hz from `offset_ms`, 1 a cycle at 0.4 ms or 3 (`pattern`), each only while
    the square is white (always, when not `seen`; for pulse j of each cycle in `blind`, as GREEN-DOME-1's third;
    only while it is black when `inverted`, as GREEN-DOME-2's on 13 Dec 2026)."""
    rng = random.Random(seed)
    colour = colours()
    slots, n = [], 0
    for _ in colour:
        while n in missed_vsyncs:
            n += 1
        slots.append(n)
        n += 1
    vsync = [GO + 0.01 + s / hz for s in slots]
    stamps = [v - 0.002 + rng.gauss(0, jitter_ms / 1000) for v in vsync]
    shown_from = [v - 0.002 + latency_ms / 1000 for v in vsync]

    def white_at(t):
        k = bisect.bisect_right(shown_from, t) - 1
        if k < 0:
            return True
        if picture == "half":
            k -= k % 2
        moved = 0
        for kind, at in ([slip] if slip and isinstance(slip[0], str) else slip or []):
            moved += (kind == "drop" and k >= at) - (kind == "double" and k > at)
        k = min(max(k + moved, 0), len(colour) - 1)
        return bool(colour[k])

    if level is not None:  # a level sensor (GREEN-DOME-2's): the line follows the picture, high on white (or black)
        rows = [("frame", t, c, k) for k, (t, c) in enumerate(zip(stamps, colour))]
        rows += [("photodiode", GO - 0.5, int(level == "inverted"), "")]
        state = level == "inverted"
        t = GO - 0.4
        while t < vsync[-1] + 0.2:
            want = white_at(t) != (level == "inverted")
            if want != state:
                rows.append(("photodiode", round(t / TICK) * TICK, int(want), ""))
                state = want
            t += 0.0005
        path.write_text("kind,harpTime,value,frame\n" + "".join(f"{k},{t:.6f},{v},{f}\n" for k, t, v, f in
                                                                 sorted(rows, key=lambda r: r[1])), encoding="utf-8")
        return
    if edges is None:
        edges, m = [], 0
        while (t0 := GO + offset_ms / 1000 + m / light_hz) < vsync[-1] + 0.2:
            for j, ms in enumerate((0.4,) if per_cycle == 1 else pattern[m % 3]):
                t = t0 + ms / 1000 * (120 / light_hz)
                if not seen or j in blind or white_at(t) != inverted:
                    edges.append(round((t + rng.gauss(0, 50e-6)) / TICK) * TICK)
            m += 1
    rows = [("frame", t, c, k) for k, (t, c) in enumerate(zip(stamps, colour))]
    rows += [("photodiode", GO - 0.5, 0, "")]
    for t in sorted(edges):
        rows += [("photodiode", t, 1, ""), ("photodiode", t + 0.0009, 0, "")]
    path.write_text("kind,harpTime,value,frame\n" + "".join(f"{k},{t:.6f},{v},{f}\n" for k, t, v, f in
                                                             sorted(rows, key=lambda r: r[1])), encoding="utf-8")


def display(path, hz=240, state="ok", why=""):
    path.write_text(json.dumps({"state": state, "mode": f"1920x1080@{hz}Hz" if state != "remote" else "",
                                "expected": "1920x1080@240Hz", "why": why}), encoding="utf-8")


def write_good(raw: Path) -> None:
    """A dome whose projector's timing passes, beside `raw`: what test_preflight's dome rows judge with."""
    recording(pt.recording_path(raw))
    display(pt.display_path(raw))


def _lines(tmp_path, rig_yml=FIXTURES / "GREEN-DOME-1.yml", show=None, **made):
    raw = tmp_path / "raw.csv"
    recording(pt.recording_path(raw), **made)
    display(pt.display_path(raw), **(show or {}))
    raw.write_text("device,measure,value,detail\n", encoding="utf-8")
    return pt.judge(raw, rig.load(rig_yml), LIMITS)


def _failed(lines):
    return {k for k, v in lines.items() if v["ok"] is False}


def test_the_pattern_is_a_9_bit_m_sequence():
    bits = code()
    assert len(set(tuple(bits[i:] + bits[:i]) for i in range(CODE))) == CODE and sum(bits) == 256


@pytest.mark.parametrize("per_cycle", [1, 3])
def test_a_dome_at_240_hz_passes_every_line(tmp_path, per_cycle):
    lines = _lines(tmp_path, per_cycle=per_cycle)
    assert _failed(lines) == set() and all(v["ok"] for v in lines.values()), lines
    assert lines["bonsai"]["framesPerSecond"] == pytest.approx(240, abs=0.3) and lines["bonsai"]["dropped"] == 0
    pd = lines["photodiode"]
    assert pd["matched"] == pd["samples"] and pd["pulsesPerPattern"] == (1 if per_cycle == 1 else 9)
    assert pd["patternMs"] == pytest.approx(1000 / 120 if per_cycle == 1 else 3000 / 120, abs=0.01)
    # 1 pulse a cycle sees one frame in two; 3 spread over the cycle see every frame
    assert pd["everyFrame"] is (per_cycle == 3)
    light = lines["light"]
    assert light["earliestMs"] <= 18 <= light["latestMs"] and abs(light["medianMs"] - 18) <= 1000 / 240 / 2 + 0.3


def test_black_frames_before_the_pattern_s_white_lead_are_dropped(tmp_path):
    # lib-coen-rigs' ProjectorFrames rows of frames drawn just before Go can reach the recording first, black (SyncSquare's
    # level before the preflight sends); read drops every frame before the first white one, so the judge is unchanged.
    raw = tmp_path / "raw.csv"
    path = pt.recording_path(raw)
    recording(path)
    head, body = path.read_text(encoding="utf-8").split("\n", 1)
    first = min(float(r.split(",")[1]) for r in body.splitlines() if r.startswith("frame,"))
    early = "".join(f"frame,{first - k / 240:.6f},0,{-k}\n" for k in (3, 2, 1))
    path.write_text(head + "\n" + early + body, encoding="utf-8")
    rec = pt.read(path)
    assert rec.frames[0][1] == 0 and rec.frames[0][2] == 1
    display(pt.display_path(raw))
    raw.write_text("device,measure,value,detail\n", encoding="utf-8")
    lines = pt.judge(raw, rig.load(FIXTURES / "GREEN-DOME-1.yml"), LIMITS)
    assert _failed(lines) == set() and lines["bonsai"]["dropped"] == 0, lines


@pytest.mark.parametrize("per_cycle", [1, 3])
@pytest.mark.parametrize("offset_ms", [0.0, 2.1, 4.0, 6.5, 8.2])
def test_any_phase_of_the_light_against_the_frames_passes(tmp_path, per_cycle, offset_ms):
    lines = _lines(tmp_path, per_cycle=per_cycle, offset_ms=offset_ms)
    assert _failed(lines) == set(), lines
    assert lines["light"]["earliestMs"] - 0.3 <= 18 <= lines["light"]["latestMs"] + 0.3


@pytest.mark.parametrize("seed", range(4))
def test_any_three_cycle_pattern_of_pulses_passes(tmp_path, seed):
    rng, pattern = random.Random(seed), []
    while len(pattern) < 3:  # a pulse is ~0.9 ms wide (BLUE-OPTO-2), so rising edges are at least 1 ms apart
        cycle = sorted(rng.uniform(0, 7.3) for _ in range(3))
        if min(b - a for a, b in zip(cycle, cycle[1:])) >= 1.0:
            pattern.append(cycle)
    lines = _lines(tmp_path, per_cycle=3, pattern=pattern, seed=seed)
    assert _failed(lines) == set(), lines


@pytest.mark.parametrize("per_cycle", [1, 3])
@pytest.mark.parametrize("latency_ms", [6.0, 12.0, 20.0, 30.0, 45.0])
def test_render_to_light_is_the_delay_the_samples_agree_on(tmp_path, per_cycle, latency_ms):
    lines = _lines(tmp_path, latency_ms=latency_ms, per_cycle=per_cycle)
    light = lines["light"]
    assert light["earliestMs"] - 0.3 <= latency_ms <= light["latestMs"] + 0.3, light
    assert abs(light["medianMs"] - latency_ms) <= 1000 / 240 / 2 + 0.3
    assert _failed(lines) == (set() if latency_ms <= 20 else {"light"})


@pytest.mark.parametrize("per_cycle", [1, 3])
def test_a_slow_projector_fails_render_to_light_alone(tmp_path, per_cycle):
    lines = _lines(tmp_path, latency_ms=35.0, per_cycle=per_cycle)
    assert _failed(lines) == {"light"} and lines["light"]["why"].endswith("25 at most")
    assert "render to light: median" in pt.verdict(lines)


def test_a_120_hz_picture_from_a_240_hz_input_fails_where_the_pulses_see_both_frames(tmp_path):
    lines = _lines(tmp_path, per_cycle=3, picture="half")
    assert _failed(lines) == {"photodiode"} and lines["light"]["ok"] is None
    assert "frames missing or doubled" in lines["photodiode"]["why"]


def test_a_120_hz_picture_is_out_of_sight_of_one_pulse_a_cycle_and_said(tmp_path):
    # One pulse each 8.33 ms samples one frame in two, so a projector showing only those looks the same: the line
    # passes on what it sees and says it saw one frame in two.
    lines = _lines(tmp_path, per_cycle=1, picture="half")
    assert lines["photodiode"]["ok"] is True and lines["photodiode"]["everyFrame"] is False
    assert lines["photodiode"]["framesSeen"] == pytest.approx(0.5, abs=0.02)


def test_windows_at_120_hz_fails_display_and_bonsai_and_the_loop_still_reads(tmp_path):
    lines = _lines(tmp_path, hz=120.0, show={"hz": 120, "state": "wrong",
                                             "why": "the projector runs at 1920x1080@120Hz, not 1920x1080@240Hz"})
    assert _failed(lines) == {"display", "bonsai"}
    assert lines["bonsai"]["framesPerSecond"] == pytest.approx(120, abs=0.3)
    assert pt.verdict(lines).startswith("display: the projector runs at 1920x1080@120Hz")


@pytest.mark.parametrize("per_cycle", [1, 3])
@pytest.mark.parametrize("kind", ["drop", "double"])
@pytest.mark.parametrize("at", [LEAD + 60, LEAD + 300, LEAD + 480])
def test_a_frame_lost_or_doubled_on_the_way_to_the_screen_is_a_slip_accepted(tmp_path, per_cycle, kind, at):
    # Pip, 14 Dec 2026: "accept a few frames repeated" (the render at TargetRenderFrequency 240): each stretch read at
    # its own delay, the slip counted and the render to light still measured.
    lines = _lines(tmp_path, per_cycle=per_cycle, slip=(kind, at))
    assert _failed(lines) == set(), lines["photodiode"]
    assert 1 <= lines["photodiode"]["slips"] <= 2 and lines["light"]["ok"] is True
    # after the slip the delay is a frame longer (doubled) or shorter (lost), so the median is up to that frame off
    assert abs(lines["light"]["medianMs"] - 18) <= 1.5 * 1000 / 240 + 0.3


@pytest.mark.parametrize("per_cycle", [1, 3])
@pytest.mark.parametrize("kind", ["drop", "double"])
def test_more_slips_than_max_slips_fail_the_photodiode(tmp_path, per_cycle, kind):
    lines = _lines(tmp_path, per_cycle=per_cycle, slip=[(kind, LEAD + 70), (kind, LEAD + 200), (kind, LEAD + 330),
                                                        (kind, LEAD + 450)])
    assert _failed(lines) == {"photodiode"} and lines["light"]["ok"] is None, lines["photodiode"]
    assert "missing or doubled" in lines["photodiode"]["why"] and lines["photodiode"]["fault"] == "mismatch"
    assert lines["photodiode"]["slips"] > LIMITS["maxSlips"]


@pytest.mark.parametrize("level", ["direct", "inverted"])
@pytest.mark.parametrize("latency_ms", [12.0, 22.0])
def test_a_level_sensor_is_read_as_a_level_and_its_delay_measured(tmp_path, level, latency_ms):
    # GREEN-DOME-2, 14 Dec 2026: its photodiode's line follows the picture with no DLP pulses
    lines = _lines(tmp_path, level=level, latency_ms=latency_ms)
    assert _failed(lines) == set(), lines
    assert lines["photodiode"]["sensor"] == ("level, inverted" if level == "inverted" else "level")
    assert abs(lines["light"]["medianMs"] - latency_ms) <= 1000 / 240 / 2 + 0.6


def test_a_level_sensor_with_many_slips_fails(tmp_path):
    lines = _lines(tmp_path, level="direct", slip=[("drop", LEAD + k) for k in (70, 200, 330, 450)])
    assert _failed(lines) == {"photodiode"} and lines["light"]["ok"] is None


@pytest.mark.parametrize("per_cycle", [1, 3])
def test_vsyncs_bonsai_missed_fail_bonsai_alone_the_screen_holding_the_frame(tmp_path, per_cycle):
    lines = _lines(tmp_path, per_cycle=per_cycle, missed_vsyncs={300, 301, 400, 450, 500, 550, 600})
    assert _failed(lines) == {"bonsai"} and lines["bonsai"]["dropped"] == 7
    assert lines["photodiode"]["matched"] == lines["photodiode"]["samples"]


def test_render_jitter_alone_drops_nothing(tmp_path):
    assert _failed(_lines(tmp_path, jitter_ms=0.6)) == set()


@pytest.mark.parametrize("per_cycle", [1, 3])
def test_a_photodiode_that_never_sees_the_square_fails_and_leaves_the_delay_unmeasured(tmp_path, per_cycle):
    # GREEN-DOME-2 in Dec 2026: the light's pulses go on, never a dark one.
    lines = _lines(tmp_path, seen=False, per_cycle=per_cycle)
    assert _failed(lines) == {"photodiode"} and lines["light"]["ok"] is None
    assert "does not see the sync square" in lines["photodiode"]["why"] and lines["photodiode"]["fault"] == "no square"


def test_a_photodiode_with_no_pulses_at_all_fails(tmp_path):
    lines = _lines(tmp_path, edges=[])
    assert _failed(lines) == {"photodiode"} and lines["photodiode"]["why"].startswith("no light pulses") and lines["photodiode"]["fault"] == "no light"


def test_scattered_pulses_give_no_light_cycle(tmp_path):
    rng = random.Random(3)
    lines = _lines(tmp_path, edges=sorted(round(rng.uniform(GO, GO + 3.5) / TICK) * TICK for _ in range(500)))
    assert _failed(lines) == {"photodiode"} and "no repeating light cycle" in lines["photodiode"]["why"] and lines["photodiode"]["fault"] == "no cycle"


def test_the_display_s_mode_is_named_when_the_loop_fails(tmp_path):
    lines = _lines(tmp_path, per_cycle=3, picture="half",
                   show={"hz": 120, "state": "wrong", "why": "the projector runs at 1920x1080@120Hz"})
    assert lines["photodiode"]["why"].endswith("(the display runs at 1920x1080@120Hz)")


def test_a_display_not_read_fails(tmp_path):
    raw = tmp_path / "raw.csv"
    recording(pt.recording_path(raw))
    raw.write_text("x\n", encoding="utf-8")
    lines = pt.judge(raw, rig.load(FIXTURES / "GREEN-DOME-1.yml"), LIMITS)
    assert _failed(lines) == {"display"} and "raw-Display.json" in lines["display"]["why"]
    assert _failed(_lines(tmp_path, show={"state": "remote", "why": "read in a Remote Desktop session"})) == {"display"}


def test_the_virtual_rig_s_projector_is_not_measured_and_never_fails(tmp_path):
    # app-rig-control's Virtual Rig writes its display as "simulated" and no timing recording: no line fails.
    raw = tmp_path / "raw.csv"
    display(pt.display_path(raw), state="simulated", why="the Virtual Rig has no projector")
    raw.write_text("x\n", encoding="utf-8")
    lines = pt.judge(raw, rig.load(FIXTURES / "GREEN-DOME-1.yml"), LIMITS)
    assert set(lines) == set(pt.KEYS)
    assert all(v["ok"] is None and v["why"] == pt.VIRTUAL for v in lines.values()) and pt.verdict(lines) == ""
    entry = {"ok": True, "why": ""}
    judge.add_timing(entry, lines)
    assert entry["ok"] is True and entry["timing"] is lines


def test_no_recording_fails_bonsai_and_measures_nothing_after_it(tmp_path):
    raw = tmp_path / "raw.csv"
    display(pt.display_path(raw))
    raw.write_text("x\n", encoding="utf-8")
    lines = pt.judge(raw, rig.load(FIXTURES / "GREEN-DOME-1.yml"), LIMITS)
    assert _failed(lines) == {"bonsai"} and lines["light"]["ok"] is None and lines["photodiode"]["ok"] is None


def test_a_rig_with_no_photodiode_line_fails_saying_so(tmp_path):
    data = yaml.safe_load((FIXTURES / "GREEN-DOME-1.yml").read_text(encoding="utf-8"))
    del data["behaviorBoard"]["main"]["wiring"]["DIPort0"]
    f = tmp_path / "rig.yml"
    f.write_text(yaml.safe_dump(data), encoding="utf-8")
    lines = _lines(tmp_path, rig_yml=f)
    assert _failed(lines) == {"photodiode"} and "names no Photodiode line" in lines["photodiode"]["why"]


def test_the_photodiode_line_is_whichever_input_rig_yml_names(tmp_path):
    data = yaml.safe_load((FIXTURES / "GREEN-DOME-1.yml").read_text(encoding="utf-8"))
    wiring = data["behaviorBoard"]["main"]["wiring"]
    wiring["DIPort1"] = wiring.pop("DIPort0")
    f = tmp_path / "rig.yml"
    f.write_text(yaml.safe_dump(data), encoding="utf-8")
    assert pt.photodiode_bit(rig.load(f)) == 1


def test_the_judge_puts_the_lines_on_the_projector_s_entry_and_fails_it(tmp_path):
    rows = [(d, "messages", "9", "") for d in ("BehaviorBoard-Main", "TimestampGeneratorGen3-Main", "StepperDriver-A",
                                                "StepperDriver-B", "LicketySplit-Left", "LicketySplit-Right")] + \
           [(d, m, v, "") for d in ("Camera-Face", "Camera-Pupil", "Camera-Body") for m, v in (("frames", "250"), ("seconds", "5"))] + \
           [("SpeakerArray", f"sounds:{s}", "1", "") for s in ("left", "right", "centre")] + [("SpeakerArray", "person", "1", "")] + \
           [("Projector", m, v, "") for m, v in (("frames", "1200"), ("seconds", "5"), ("person", "1"))]
    raw = tmp_path / "raw.csv"
    recording(pt.recording_path(raw), latency_ms=40.0)
    display(pt.display_path(raw))
    raw.write_text("device,measure,value,detail\n" + "".join(",".join(r) + "\n" for r in rows), encoding="utf-8")
    record = judge.judge(FIXTURES / "GREEN-DOME-1.yml", raw, THRESHOLDS, "GREEN-DOME-1", "abc")
    projector = next(d for d in record["devices"] if d["device"] == "Projector")
    assert not record["passed"] and not projector["ok"]
    assert set(projector["timing"]) == set(pt.KEYS)
    assert projector["why"].startswith("render to light: median ")
    assert all("timing" not in d for d in record["devices"] if d["device"] != "Projector")


def test_a_pulse_lit_through_the_pattern_is_dropped_and_the_rest_pass(tmp_path):
    # GREEN-DOME-1, 13 Dec 2026: 3 pulses a 120 Hz cycle, one lit throughout; counted, it held the match at 85%
    lines = _lines(tmp_path, per_cycle=3, blind=(1,))
    assert _failed(lines) == set(), lines
    pd = lines["photodiode"]
    assert pd["blindPulses"] == 3 and pd["pulsesPerPattern"] == 9 and pd["matched"] == pd["samples"]
    assert pd["everyFrame"] and abs(lines["light"]["medianMs"] - 18) <= 1000 / 240 / 2 + 0.3


def test_a_blind_pulse_hides_no_lost_frame(tmp_path):
    lines = _lines(tmp_path, per_cycle=3, blind=(1,), slip=[("drop", LEAD + k) for k in (70, 200, 330, 450)])
    assert _failed(lines) == {"photodiode"} and lines["photodiode"]["fault"] == "mismatch"
    one = _lines(tmp_path, per_cycle=3, blind=(1,), slip=("drop", LEAD + 300))
    assert one["photodiode"]["slips"] >= 1  # one slip seen, and accepted


def test_every_pulse_blind_still_sees_no_square(tmp_path):
    lines = _lines(tmp_path, per_cycle=3, blind=(0, 1, 2))
    assert _failed(lines) == {"photodiode"} and lines["photodiode"]["fault"] == "no square"
    assert lines["photodiode"]["blindPulses"] == 9 and lines["light"]["ok"] is None


def test_a_pulse_missed_now_and_then_on_every_phase_still_sees_no_square(tmp_path):
    rng, out = random.Random(5), tmp_path / "full.csv"
    recording(out, per_cycle=3, seen=False)
    edges = [e for e in pt.rising_edges(pt.read(out).di, 0) if rng.random() > 0.02]
    lines = _lines(tmp_path, per_cycle=3, edges=edges)
    assert _failed(lines) == {"photodiode"} and lines["photodiode"]["fault"] == "no square"
    assert "went dark at only" in lines["photodiode"]["why"]


def test_no_light_on_white_says_so_and_names_the_sensor_s_position(tmp_path):
    # GREEN-DOME-2, 13 Dec 2026: no pulses while the square was white, pulses only on black frames
    lines = _lines(tmp_path, per_cycle=3, inverted=True)
    pd = lines["photodiode"]
    assert _failed(lines) == {"photodiode"} and pd["fault"] == "no light" and lines["light"]["ok"] is None
    assert pd["why"].startswith("no light while the square was white") and "sits under the square" in pd["why"]
