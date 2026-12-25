"""Lick crosstalk between the two spouts' detectors: synthetic streams, and two real ones cut short (BLUE-OPTO-2's
bridged left-to-right contacts of 23 Dec 2026, raw register-32 files; GREEN-DOME-1's 23 Nov 2026 run, a mouse licking
both spouts, onsets from its summary)."""

import csv
import json
from pathlib import Path

import numpy as np
import pytest
import yaml

from coen_qc_preflight_rig import cli
from coen_qc_preflight_rig import lick_crosstalk as lc

FIXTURES = Path(__file__).parent / "fixtures" / "lick-crosstalk"
BRIDGED = FIXTURES / "blue-opto-2-2026-12-23-bridged"
TWO_SPOUTS = FIXTURES / "green-dome-1-2026-11-23-two-spouts.csv"
LIMITS = yaml.safe_load((Path(__file__).parents[1] / "config" / "thresholds.yml").read_text(encoding="utf-8"))["lickCrosstalk"]
L, R = "LicketySplit-Left", "LicketySplit-Right"


def licks(onsets, ms=40.0) -> lc.Contacts:
    on = np.asarray(onsets, dtype=float)
    return lc.Contacts(on, on + ms / 1000)


def direction(pairs, a):
    return next(p for p in pairs if p["from"] == a)


EVERY = np.arange(100) * 0.15  # a lick each 150 ms, 40 ms long


def test_a_bridge_fails_its_direction_only():
    pairs = lc.judge({L: licks(EVERY), R: licks(EVERY + 0.001, ms=30)}, LIMITS)
    left = direction(pairs, L)
    assert (left["coupled"], left["onsets"], left["reverse"], left["rule"], left["ok"]) == (100, 100, 0, "count", False)
    assert left["medianLatencyMs"] == pytest.approx(1.0)
    assert "LicketySplit-Left's spout registers on LicketySplit-Right's" in left["why"]
    assert direction(pairs, R)["ok"] and direction(pairs, R)["coupled"] == 0


def test_a_mouse_alternating_spouts_is_not_coupled():
    # the tongue on the right spout 60 ms after the left onset, the left contact over at 40 ms
    pairs = lc.judge({L: licks(EVERY), R: licks(EVERY + 0.06)}, LIMITS)
    assert [(p["coupled"], p["ok"]) for p in pairs] == [(0, True), (0, True)]


def test_a_mouse_touching_both_spouts_at_once_both_ways_passes():
    # each spout first half the time, the other 2 ms later, inside the first's contact
    left = np.r_[EVERY[:50], EVERY[50:] + 0.002]
    right = np.r_[EVERY[:50] + 0.002, EVERY[50:]]
    pairs = lc.judge({L: licks(left), R: licks(right)}, LIMITS)
    assert [(p["coupled"], p["reverse"], p["ok"]) for p in pairs] == [(50, 50, True), (50, 50, True)]


def test_a_bridge_driving_both_detectors_on_the_same_tick_fails_by_ties():
    # B's onset on A's tick is coupled neither way, so one_way never holds; the ties rule catches it
    pairs = lc.judge({L: licks(EVERY), R: licks(EVERY, ms=30)}, LIMITS)
    assert [(p["coupled"], p["reverse"], p["ties"], p["rule"], p["ok"]) for p in pairs] == [(0, 0, 100, "ties", False)] * 2
    assert "100 of LicketySplit-Right's 100 onsets started within 64 us of a LicketySplit-Left onset" in direction(pairs, L)["why"]


def test_a_bridge_driving_both_detectors_a_tick_apart_in_either_order_fails_by_ties():
    # two boards stamp one instant a tick apart, either first: counted on the tick alone this passed (163 and 137 coupled)
    jitter = np.random.default_rng(0).choice([-lc.TICK_S, lc.TICK_S], 300)
    t = np.arange(300) * 0.15
    pairs = lc.judge({L: licks(t), R: licks(t + jitter, ms=30)}, LIMITS)
    assert [(p["coupled"], p["reverse"], p["ties"], p["rule"]) for p in pairs] == [(0, 0, 300, "ties")] * 2


def test_ties_reach_TIE_TICKS_and_no_further():
    a = np.array([1.0])
    assert [lc.ties(a, a + k * lc.TICK_S) for k in (-3, -2, 0, 2, 3)] == [0, 1, 1, 1, 0]


@pytest.mark.parametrize("n, rule", [(LIMITS["minTies"] - 1, None), (LIMITS["minTies"], "ties")])
def test_a_few_incidental_ties_pass_and_minTies_fails(n, rule):
    # a mouse alternating spouts, n of its right onsets landing on a left onset's tick
    right = np.r_[EVERY[:n], EVERY[n:] + 0.06]
    pairs = lc.judge({L: licks(EVERY), R: licks(right)}, LIMITS)
    assert [(p["coupled"], p["ties"], p["rule"]) for p in pairs] == [(0, n, rule)] * 2


def test_an_onset_past_the_window_or_after_the_contact_is_not_coupled():
    a = licks([0.0], ms=40)
    assert len(lc.coupled_latencies(a, [0.030], 0.020)) == 0  # inside the contact, past 20 ms
    short = licks([0.0], ms=5)
    assert len(lc.coupled_latencies(short, [0.008], 0.020)) == 0  # inside the window, the contact over
    assert len(lc.coupled_latencies(lc.Contacts(short.on), [0.008], 0.020)) == 1  # onsets alone: the window decides
    assert len(lc.coupled_latencies(a, [-0.001], 0.020)) == 0  # before any contact
    assert len(lc.coupled_latencies(a, [0.0, 2 * lc.TICK_S], 0.020)) == 0  # on A's tick or 2 after: a tie, not coupled
    assert len(lc.coupled_latencies(a, [3 * lc.TICK_S], 0.020)) == 1


@pytest.mark.parametrize("n, rule", [(LIMITS["minCoupled"] - 1, None), (LIMITS["minCoupled"], "count")])
def test_minCoupled_is_where_a_direction_fails_by_count(n, rule):
    right = np.r_[EVERY[:n] + 0.001, EVERY + 0.08]  # with right licks of its own, so under minShare
    entry = direction(lc.judge({L: licks(EVERY), R: licks(right)}, LIMITS), L)
    assert (entry["rule"], entry["ok"]) == (rule, rule is None)


@pytest.mark.parametrize("coupled, own, rule", [(4, 1, "share"), (3, 0, None), (4, 2, None), (13, 1, "share")])
def test_a_detector_firing_almost_only_inside_the_other_s_contacts_fails_by_share(coupled, own, rule):
    # minShareCoupled 4 and minShare 0.8: 4 of 5 and 13 of 14 fail (BLUE-OPTO-2's 18 and 22 Dec), 3 of 3 and 4 of 6 pass
    right = np.r_[EVERY[:coupled] + 0.001, EVERY[50:50 + own] + 0.08]
    entry = direction(lc.judge({L: licks(EVERY), R: licks(right)}, LIMITS), L)
    assert (entry["rule"], entry["ok"]) == (rule, rule is None)


def test_the_reverse_count_raises_the_bar():
    # 30 coupled one way, 10 the other: under minRatio times 11
    left = np.r_[EVERY[:30], EVERY[30:40] + 0.002]
    right = np.r_[EVERY[:30] + 0.002, EVERY[30:40]]
    assert direction(lc.judge({L: licks(left), R: licks(right)}, LIMITS), L)["ok"]


def message(seconds: float, value: int, address: int = 32) -> bytes:
    body = bytes([3, 11, address, 255, 0x11]) + int(seconds).to_bytes(4, "little") + \
        round((seconds % 1) / 32e-6).to_bytes(2, "little") + bytes([value])
    return body + bytes([sum(body) & 0xFF])


def test_harp_events_reads_its_register_and_drops_a_cut_off_message():
    data = message(10.5, 1) + message(10.6, 1, address=33) + message(10.54, 0) + message(11.0, 1)[:7]
    events = lc.harp_events(data)
    assert [v for _, v in events] == [1, 0]
    assert events[0][0] == pytest.approx(10.5, abs=32e-6)


def test_harp_events_skips_a_message_with_a_bad_length_byte_and_reads_on():
    good = [message(10.0 + k / 10, k % 2) for k in range(6)]
    bad = bytearray(good[2])
    bad[1] = 200  # read by its length, this one swallowed the rest of the file
    events = lc.harp_events(b"".join(good[:2]) + bytes(bad) + b"".join(good[3:]) + bytes(26))
    assert [round(t, 3) for t, _ in events] == [10.0, 10.1, 10.3, 10.4, 10.5]
    flipped = bytearray(good[2])
    flipped[11] ^= 1  # the byte changed, so the checksum fails
    assert len(lc.harp_events(b"".join(good[:2]) + bytes(flipped) + b"".join(good[3:]))) == 5


def test_contacts_end_at_infinity_when_still_on_and_ignore_a_first_low():
    c = lc.contacts([(1.0, 0), (2.0, 1), (2.04, 0), (3.0, 1)])
    assert list(c.on) == [2.0, 3.0] and list(c.off) == [2.04, np.inf]


def test_a_real_bridged_run_fails_left_to_right_only():
    detectors = lc.experiment_detectors(BRIDGED)
    assert sorted(detectors) == [L, R] and len(detectors[L].on) == 150
    pairs = lc.judge(detectors, LIMITS)
    left, right = direction(pairs, L), direction(pairs, R)
    assert not left["ok"] and left["coupled"] >= 0.9 * left["onsets"] and left["medianLatencyMs"] < 2
    assert right["ok"] and right["coupled"] <= 2
    assert left["ties"] == 0  # its closest onsets 288 us apart, past TIE_TICKS


def test_a_real_mouse_licking_both_spouts_passes():
    with open(TWO_SPOUTS, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    detectors = {name: lc.Contacts(np.sort([float(r["harpTime"]) for r in rows if r["device"] == name])) for name in (L, R)}
    assert 300 <= len(rows) <= 500
    pairs = lc.judge(detectors, LIMITS)
    assert all(p["ok"] for p in pairs)
    assert min(p["coupled"] for p in pairs) >= 5  # close onsets there are, both ways


def test_the_licks_command_writes_the_run_record(tmp_path):
    out = tmp_path / "licks.json"
    assert cli.main(["licks", str(BRIDGED), str(out)]) == 1
    record = json.loads(out.read_text(encoding="utf-8"))
    assert (record["version"], record["experiment"], record["passed"]) == (1, BRIDGED.name, False)
    assert record["limits"] == LIMITS
    assert [(p["rule"], p["ok"]) for p in record["pairs"]] == [("count", False), (None, True)]


def test_the_licks_command_needs_two_detectors(tmp_path, capsys):
    (tmp_path / L).mkdir()
    (tmp_path / L / f"{L}_32_2026-12-23T10-40-39+00-00.bin").write_bytes(message(1.0, 1))
    assert cli.main(["licks", str(tmp_path), str(tmp_path / "out.json")]) == 3
    assert "two needed" in capsys.readouterr().err and not (tmp_path / "out.json").exists()
