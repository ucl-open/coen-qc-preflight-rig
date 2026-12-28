"""Lick crosstalk between the two spouts' detectors: synthetic streams, and two real ones cut short (BLUE-OPTO-2's
bridged left-to-right contacts of 23 Dec 2026, raw register-32 files; GREEN-DOME-1's 23 Nov 2026 run, a mouse licking
both spouts, onsets from its summary)."""

import csv
import json
import subprocess
import sys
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


def test_near_runs_from_3_ticks_to_NEAR_TICKS():
    a = np.array([1.0])
    assert [lc.near(a, a + k * lc.TICK_S) for k in (-11, -10, -3, -2, 0, 3, 10, 11)] == [0, 1, 1, 0, 0, 1, 1, 0]


def busy_mouse(rng, n, seconds=3600.0):
    """A licking mouse on one spout: bouts of 5 to 40 licks at 7 Hz, on the Harp tick (the stand-in audit's generator)."""
    on, t = [], 0.0
    while len(on) < n and t < seconds:
        t += rng.exponential(seconds / (n / 20))
        k = rng.integers(5, 40)
        on += list(t + np.arange(k) / 7.0 + rng.normal(0, 0.01, k))
    return np.sort(np.round(np.asarray(on[:n]) / lc.TICK_S) * lc.TICK_S)


def test_a_busy_mouse_touching_both_spouts_almost_at_once_passes():
    # 2% of its left licks also on the right within +/-200 us: about 25 ties, which minTies alone failed (stand-in audit),
    # but with more near beside them, as GREEN-DOME-1's mouse (1 tie, 5 near)
    rng = np.random.default_rng(1)
    for _ in range(3):
        left = busy_mouse(rng, 3000)
        double = rng.choice(left, 60, replace=False) + rng.uniform(-200e-6, 200e-6, 60)
        right = np.sort(np.r_[busy_mouse(rng, 2940), np.round(double / lc.TICK_S) * lc.TICK_S])
        pairs = lc.judge({L: licks(left, 35), R: licks(right, 35)}, LIMITS)
        assert pairs[0]["ties"] >= LIMITS["minTies"] and pairs[0]["near"] > pairs[0]["ties"]
        assert all(p["ok"] for p in pairs)


def test_a_bridge_up_to_2_ticks_apart_in_a_busy_two_spout_run_fails_by_ties():
    rng = np.random.default_rng(2)
    left = busy_mouse(rng, 3000)
    bridged = rng.choice(left, 20, replace=False) + rng.integers(-2, 3, 20) * lc.TICK_S
    right = np.sort(np.r_[busy_mouse(rng, 1000), bridged])
    pairs = lc.judge({L: licks(left, 35), R: licks(right, 35)}, LIMITS)
    assert [p["rule"] for p in pairs] == ["ties"] * 2 and pairs[0]["ties"] >= 20


@pytest.mark.parametrize("near, rule", [(5, "ties"), (6, None)])
def test_ties_fail_only_at_minTieRatio_times_near(near, rule):
    # 10 right onsets on a left onset's tick, `near` more 5 ticks after one, the rest 60 ms after
    right = np.r_[EVERY[:10], EVERY[10:10 + near] + 5 * lc.TICK_S, EVERY[10 + near:] + 0.06]
    pairs = lc.judge({L: licks(EVERY), R: licks(right)}, LIMITS)
    assert [(p["ties"], p["near"], p["rule"]) for p in pairs] == [(10, near, rule)] * 2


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


def test_contacts_ignore_an_event_repeating_the_state():
    c = lc.contacts([(2.0, 1), (2.01, 1), (2.04, 0), (2.05, 0), (3.0, 1)])
    assert list(c.on) == [2.0, 3.0] and list(c.off) == [2.04, np.inf]


@pytest.mark.parametrize("times, kept", [
    ([1, 2, 1e9, 3, 4], [1, 2, 3, 4]),  # stamped hours ahead: dropping all after the jump would lose 3 and 4
    ([1, 2, 0.5, 3, 4], [1, 2, 3, 4]),  # back in time
    ([1e9, 1, 2, 3], [1, 2, 3]),
    ([1, 2, 2, 3], [1, 2, 2, 3]),  # the same tick twice is in order
    ([], []),
])
def test_in_time_order_drops_a_stray_event_wherever_its_time(times, kept):
    assert [t for t, _ in lc.in_time_order([(t, 1) for t in times])] == kept


def test_a_real_bridged_run_fails_left_to_right_only():
    detectors = lc.experiment_detectors(BRIDGED)
    assert sorted(detectors) == [L, R] and len(detectors[L].on) == 150
    pairs = lc.judge(detectors, LIMITS)
    left, right = direction(pairs, L), direction(pairs, R)
    assert not left["ok"] and left["coupled"] >= 0.9 * left["onsets"] and left["medianLatencyMs"] < 2
    assert right["ok"] and right["coupled"] <= 2
    assert (left["ties"], left["near"]) == (0, 3)  # its closest onsets 288 us apart, past TIE_TICKS


def test_a_real_mouse_licking_both_spouts_passes():
    with open(TWO_SPOUTS, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    detectors = {name: lc.Contacts(np.sort([float(r["harpTime"]) for r in rows if r["device"] == name])) for name in (L, R)}
    assert 300 <= len(rows) <= 500
    pairs = lc.judge(detectors, LIMITS)
    assert all(p["ok"] for p in pairs)
    assert min(p["coupled"] for p in pairs) >= 5  # close onsets there are, both ways
    assert [(p["ties"], p["near"]) for p in pairs] == [(1, 5)] * 2  # at 2, 3, 3, 3, 4 and 5 ticks


def raw_run(folder: Path, messages: dict[str, list[bytes]]) -> Path:
    for name, parts in messages.items():
        (folder / name).mkdir(parents=True)
        (folder / name / f"{name}_32_2026-12-23T10-40-39+00-00.bin").write_bytes(b"".join(parts))
    return folder


def run_messages(folder: Path) -> dict[str, list[bytes]]:
    """Each detector's register-32 messages, whole, of a run folder of one file each."""
    out = {}
    for name in (L, R):
        data = next((folder / name).glob("*.bin")).read_bytes()
        out[name] = [data[i:i + lc.WIDTH] for i in range(0, len(data), lc.WIDTH)]
    return out


def two_spouts_messages() -> dict[str, list[bytes]]:
    """GREEN-DOME-1's onsets as raw files: each contact 30 ms, or to 1 ms before the next onset."""
    with open(TWO_SPOUTS, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    out = {}
    for name in (L, R):
        on = np.sort([float(r["harpTime"]) for r in rows if r["device"] == name])
        off = np.minimum(on + 0.03, np.r_[on[1:] - 0.001, np.inf])
        out[name] = [m for a, b in zip(on, off) for m in (message(a, 1), message(b, 0))]
    return out


def verdicts(detectors):
    return [(p["coupled"], p["reverse"], p["ties"], p["near"], p["rule"]) for p in lc.judge(detectors, LIMITS)]


# A garbled message that passed its checksum after a resync, with a garbage time: unsorted, one stray onset mid-file
# cut the bridged run's coupled count from 146 to 71 (fourth stand-in audit, 25 Dec 2026).
@pytest.mark.parametrize("run", ["bridged", "two spouts"])
@pytest.mark.parametrize("name", [L, R])
@pytest.mark.parametrize("at", [0.1, 0.5, 0.9])
@pytest.mark.parametrize("seconds, value", [(3.9e9, 1), (3.9e9, 0), (1.0, 1), (1.0, 0)])
def test_a_stray_message_out_of_time_order_changes_no_count(tmp_path, run, name, at, seconds, value):
    messages = run_messages(BRIDGED) if run == "bridged" else two_spouts_messages()
    clean = lc.experiment_detectors(raw_run(tmp_path / "clean", messages))
    k = int(at * len(messages[name]))
    messages[name] = messages[name][:k] + [message(seconds, value)] + messages[name][k:]
    damaged = lc.experiment_detectors(raw_run(tmp_path / "damaged", messages))
    assert verdicts(damaged) == verdicts(clean)
    assert (damaged[name].dropped, clean[name].dropped) == (1, 0)
    if run == "bridged":
        assert verdicts(clean)[0][0] == 146 and verdicts(clean)[0][4] == "count"
    else:
        assert all(rule is None for *_, rule in verdicts(clean))


def stepped_back(messages: list[bytes], at: float, seconds: float = 10.0) -> list[bytes]:
    """The messages with the board's clock stepping `seconds` back `at` that fraction of the way through."""
    k = int(at * len(messages))
    return messages[:k] + [message(t - seconds, v) for m in messages[k:] for t, v in lc.harp_events(m)]


@pytest.mark.parametrize("strays, rule", [(LIMITS["maxDropped"], "count"), (LIMITS["maxDropped"] + 1, "unreadable")])
def test_more_than_maxDropped_events_out_of_order_is_unreadable(tmp_path, strays, rule):
    # forged messages, one dropped each, spread through the left file: maxDropped of them are still judged
    messages = run_messages(BRIDGED)
    left = messages[L]
    for j in range(strays):
        k = (j + 1) * len(left) // (strays + 1)
        left = left[:k] + [message(1.0, 1)] + left[k:]
    messages[L] = left
    detectors = lc.experiment_detectors(raw_run(tmp_path, messages))
    assert detectors[L].dropped == strays
    assert direction(lc.judge(detectors, LIMITS), L)["rule"] == rule


def test_a_clock_stepping_back_mid_file_is_unreadable_not_a_bridge(tmp_path):
    # 10 s back halfway through the bridged run's left file: 22 dropped cut coupled from 146 to 63 (fifth stand-in audit)
    messages = run_messages(BRIDGED)
    messages[L] = stepped_back(messages[L], 0.5)
    out = tmp_path / "out.json"
    assert cli.main(["licks", str(raw_run(tmp_path / "run", messages)), str(out)]) == cli.LICKS_UNREADABLE
    record = json.loads(out.read_text(encoding="utf-8"))
    assert not record["passed"] and record["dropped"] == {L: 22, R: 0}
    assert [(p["rule"], p["ok"]) for p in record["pairs"]] == [("unreadable", False)] * 2
    why = record["pairs"][0]["why"]
    assert "LicketySplit-Left's file's times ran backwards: 22 events out of time order were dropped" in why
    assert "not a bridge" in record["pairs"][1]["why"]


def test_a_bridge_found_outranks_an_unreadable_detector(tmp_path):
    # a third detector's clock stepped back: its pairs are unreadable, the bridged pair is still a bridge
    messages = run_messages(BRIDGED)
    third = "LicketySplit-Third"
    messages[third] = stepped_back(messages[R], 0.5)
    out = tmp_path / "out.json"
    assert cli.main(["licks", str(raw_run(tmp_path / "run", messages)), str(out)]) == cli.LICKS_BRIDGE
    rules = {(p["from"], p["to"]): p["rule"] for p in json.loads(out.read_text(encoding="utf-8"))["pairs"]}
    assert rules[(L, R)] == "count" and rules[(L, third)] == rules[(third, R)] == "unreadable"


def test_the_licks_command_s_exit_codes_never_collide_with_a_crash_or_a_usage_error(tmp_path):
    codes = {cli.LICKS_CLEAN, cli.LICKS_TOO_FEW, cli.LICKS_UNREADABLE, cli.LICKS_BRIDGE}
    assert len(codes) == 4 and not codes & {1, 2}
    run = [sys.executable, "-m", "coen_qc_preflight_rig.cli", "licks", str(BRIDGED), str(tmp_path / "out.json")]
    crash = subprocess.run(run + ["--thresholds", str(tmp_path / "missing.yml")], capture_output=True)
    assert crash.returncode == 1 and b"FileNotFoundError" in crash.stderr
    assert subprocess.run(run + ["--no-such-flag"], capture_output=True).returncode == 2
    assert subprocess.run(run, capture_output=True).returncode == cli.LICKS_BRIDGE


def test_a_clean_run_exits_0(tmp_path):
    out = tmp_path / "out.json"
    assert cli.main(["licks", str(raw_run(tmp_path / "run", two_spouts_messages())), str(out)]) == cli.LICKS_CLEAN
    assert json.loads(out.read_text(encoding="utf-8"))["passed"]


def test_the_licks_command_writes_the_run_record(tmp_path):
    out = tmp_path / "licks.json"
    assert cli.main(["licks", str(BRIDGED), str(out)]) == cli.LICKS_BRIDGE
    record = json.loads(out.read_text(encoding="utf-8"))
    assert (record["version"], record["experiment"], record["passed"]) == (1, BRIDGED.name, False)
    assert record["limits"] == LIMITS and record["dropped"] == record["unread"] == {L: 0, R: 0}
    assert [(p["rule"], p["ok"]) for p in record["pairs"]] == [("count", False), (None, True)]


def test_the_licks_command_needs_two_detectors(tmp_path, capsys):
    (tmp_path / L).mkdir()
    (tmp_path / L / f"{L}_32_2026-12-23T10-40-39+00-00.bin").write_bytes(message(1.0, 1))
    assert cli.main(["licks", str(tmp_path), str(tmp_path / "out.json")]) == cli.LICKS_TOO_FEW
    assert "two needed" in capsys.readouterr().err and not (tmp_path / "out.json").exists()


def test_the_licks_command_refuses_a_missing_experiment_folder_as_a_usage_error(tmp_path, capsys):
    # not 3, a rig with one detector: a wrong path is the caller's mistake, not the rig's
    with pytest.raises(SystemExit) as stop:
        cli.main(["licks", str(tmp_path / "no-such-run"), str(tmp_path / "out.json")])
    assert stop.value.code == 2 and "no experiment folder" in capsys.readouterr().err
    assert not (tmp_path / "out.json").exists()


def bad_checksums(messages: list[bytes]) -> list[bytes]:
    return [m[:-1] + bytes([(m[-1] + 1) & 0xFF]) for m in messages]


# A file whose bytes yield no event read as 0 onsets and passed clean (stand-in audit at 6acc2dd, 26 Dec 2026).
@pytest.mark.parametrize("damage", ["noise", "zeros", "bad checksums"])
def test_a_lick_file_that_yields_no_event_is_unreadable_not_clean(tmp_path, damage):
    messages = two_spouts_messages()
    size = len(b"".join(messages[R]))
    messages[R] = {"noise": [np.random.default_rng(1).bytes(size)], "zeros": [bytes(size)],
                   "bad checksums": bad_checksums(messages[R])}[damage]
    out = tmp_path / "out.json"
    assert cli.main(["licks", str(raw_run(tmp_path / "run", messages)), str(out)]) == cli.LICKS_UNREADABLE
    record = json.loads(out.read_text(encoding="utf-8"))
    assert not record["passed"] and record["unread"] == {L: 0, R: 1}
    assert [p["rule"] for p in record["pairs"]] == ["unreadable"] * 2
    assert f"{R} has 1 lick file of at least one message's length with no readable Harp" in record["pairs"][0]["why"]


def test_one_whole_message_s_bytes_is_where_a_file_counts_as_unread(tmp_path):
    for k, data in enumerate([b"", bytes(lc.WIDTH - 1), bytes(lc.WIDTH)]):
        (tmp_path / f"LicketySplit-Left_32_{k}.bin").write_bytes(data)
    assert [lc.read_contacts([p]).unread for p in sorted(tmp_path.glob("*.bin"))] == [0, 0, 1]


def reply(kind: int, value: int, address: int = 32) -> bytes:
    # a read (1) or write (2) reply to the register, timestamped U8, as the board answers one
    body = bytes([kind, 11, address, 255, 0x11]) + (1000).to_bytes(4, "little") + bytes([0, 0, value])
    return body + bytes([sum(body) & 0xFF])


# A never-licked spout whose file held only a read or write reply counted as unread (final audit of #33, 26 Dec 2026).
@pytest.mark.parametrize("data, unread", [(reply(1, 0), 0), (reply(2, 0) + reply(1, 0), 0), (reply(1, 0)[:-1] + b"\0", 1),
                                          (np.random.default_rng(1).bytes(4096), 1)],
                         ids=["read reply", "write and read replies", "bad checksum", "noise"])
def test_a_file_counts_as_unread_only_with_no_valid_message_of_any_type(tmp_path, data, unread):
    path = tmp_path / "LicketySplit-Right_32_0.bin"
    path.write_bytes(data)
    found = lc.read_contacts([path])
    assert (found.unread, len(found.on)) == (unread, 0)


def test_a_never_licked_spout_with_only_a_read_reply_is_clean_not_unreadable(tmp_path):
    messages = two_spouts_messages()
    messages[R] = [reply(1, 0)]
    out = tmp_path / "out.json"
    assert cli.main(["licks", str(raw_run(tmp_path / "run", messages)), str(out)]) == cli.LICKS_CLEAN
    assert json.loads(out.read_text(encoding="utf-8"))["unread"] == {L: 0, R: 0}


def test_a_detector_with_one_contact_is_readable(tmp_path):
    # 18 real files hold just 2 events, one contact on and off (recount, 26 Dec 2026)
    messages = two_spouts_messages()
    messages[R] = [message(1000.0, 1), message(1000.03, 0)]
    out = tmp_path / "out.json"
    assert cli.main(["licks", str(raw_run(tmp_path / "run", messages)), str(out)]) == cli.LICKS_CLEAN
    assert json.loads(out.read_text(encoding="utf-8"))["unread"] == {L: 0, R: 0}


def test_a_file_cut_at_a_disk_block_loses_only_its_last_message(tmp_path):
    # 38 real files end at a multiple of 4,096 bytes, mid-message (recount, 26 Dec 2026)
    messages = two_spouts_messages()
    data = b"".join(messages[L])
    assert len(data) > 4096 and 4096 % lc.WIDTH
    messages[L] = [data[:4096]]
    detectors = lc.experiment_detectors(raw_run(tmp_path, messages))
    assert detectors[L].unread == 0 and detectors[L].dropped == 0
    assert len(lc.harp_events(data[:4096])) == 4096 // lc.WIDTH
    assert all(rule is None for *_, rule in verdicts(detectors))
