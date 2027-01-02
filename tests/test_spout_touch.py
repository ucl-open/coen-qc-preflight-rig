"""The water bridge check (spout_touch): with no mouse, the check waits for the person at the rig to touch each spout; a touch on one spout that also registers on the other is water or a wire bridging them (BLUE-OPTO-2, 16 to 23 Dec
2026), judged on the check's LickTouches.csv as Preflight.cs WriteLickTouches writes it."""

import json
from pathlib import Path

import numpy as np
import pytest
import yaml

from coen_qc_preflight_rig import judge, lick_crosstalk, spout_touch

FIXTURES = Path(__file__).parent / "fixtures"
THRESHOLDS = Path(__file__).parents[1] / "config" / "thresholds.yml"
LIMITS = yaml.safe_load(THRESHOLDS.read_text(encoding="utf-8"))
WINDOW_MS = LIMITS["lickCrosstalk"]["windowMs"]
SPOUTS = ["LicketySplit-Left", "LicketySplit-Right"]
TICK = 32e-6


def _touches(device, starts, hold=0.08):
    """A spout touched at each of `starts` (seconds) for `hold` s: its LickState rows on and off."""
    return [(device, t, 1) for t in starts] + [(device, t + hold, 0) for t in starts]


def write(check, rows):
    """The check's LickTouches.csv as WriteLickTouches writes it: the rows in time order, the board's time to the us."""
    check.mkdir(parents=True, exist_ok=True)
    body = "".join(f"{d},{t:.6f},{v}\n" for d, t, v in sorted(rows, key=lambda r: r[1]))
    spout_touch.path(check).write_text("device,harpTime,value\n" + body, encoding="utf-8")
    return check


# A person touching the left spout 5 times, then the right 5 times, half a second apart, no bridge
CLEAN = _touches("LicketySplit-Left", [100 + 0.5 * k for k in range(5)]) + \
    _touches("LicketySplit-Right", [104 + 0.5 * k for k in range(5)])


def write_good(check):
    """Each spout touched 5 times, none registering on the other: what every other test's check holds."""
    return write(check, CLEAN)


def _bridged(lag_s, share=1.0):
    """The clean touches with the right detector also firing `lag_s` after a `share` of the left touches (as on B2)."""
    lefts = [100 + 0.5 * k for k in range(5)]
    echoed = lefts[: round(share * len(lefts))]
    return CLEAN + [r for t in echoed for r in _touches("LicketySplit-Right", [t + lag_s], hold=0.05)]


def _verdicts(tmp_path, rows):
    return _judge(spout_touch.read(write(tmp_path, rows)))


def _judge(found):
    return {name: spout_touch.verdict(name, SPOUTS, found, WINDOW_MS, LIMITS["spoutTouch"]) for name in SPOUTS}


def test_each_spout_touched_alone_passes(tmp_path):
    got = _verdicts(tmp_path, CLEAN)
    assert got["LicketySplit-Left"] == ("", {"touches": 5, "linked": 0, "linkedFrom": None, "linkedMedianMs": None})
    assert got["LicketySplit-Right"][0] == ""


@pytest.mark.parametrize("lag_ms", [0.45, 1.18, 14.3])  # B2's strong and weak coupling (PR #33's runs)
def test_a_left_touch_that_registers_on_the_right_fails_the_right_as_bridged(tmp_path, lag_ms):
    got = _verdicts(tmp_path, _bridged(lag_ms / 1000))
    why, found = got["LicketySplit-Right"]
    assert found == {"touches": 5, "linked": 5, "linkedFrom": "LicketySplit-Left", "linkedMedianMs": round(lag_ms, 2)}
    assert why == (f"5 of its 10 contacts came with a touch on LicketySplit-Left's spout (median {round(lag_ms, 2):g} ms "
                   "after it): water or a wire bridges the spouts, or both were touched at once; dry both spouts, "
                   "then Retest, touching one at a time")
    why, found = got["LicketySplit-Left"]
    assert why.startswith("5 of LicketySplit-Right's 10 contacts came with a touch on LicketySplit-Left's spout")
    assert (found["touches"], found["linked"]) == (5, 0), "the left is touched, and drives the other: both fail"


@pytest.mark.parametrize("source, echo", [("LicketySplit-Left", "LicketySplit-Right"), ("LicketySplit-Right", "LicketySplit-Left")])
@pytest.mark.parametrize("lag_ms", [1.18, 5.0, 14.3])
def test_a_weak_bridge_fails_both_when_the_taps_end_before_its_echo(tmp_path, source, echo, lag_ms):
    # B2's weak bridge echoed 5 to 15 ms after the onset, as late as after a 5 ms tap has ended: windowMs alone decides
    taps = [100 + 0.5 * k for k in range(5)]
    got = _verdicts(tmp_path, _touches(source, taps, hold=0.005) + _touches(echo, [t + lag_ms / 1000 for t in taps], hold=0.05)
                    + _touches(echo, [110 + t for t in taps]))
    assert got[echo][0].startswith("5 of its 10 contacts came with") and got[source][0].startswith(f"5 of {echo}'s 10 contacts")


def test_one_linked_contact_fails(tmp_path):
    # maxLinked 0: a person touching one spout at a time links none; B2 linked 47 of 68 left contacts at its weakest start
    assert _verdicts(tmp_path, _bridged(0.002, share=0.2))["LicketySplit-Right"][1]["linked"] == 1
    assert _verdicts(tmp_path, _bridged(0.002, share=0.2))["LicketySplit-Right"][0].startswith("1 of its 6 contacts")


def test_a_contact_on_both_at_once_is_linked_on_both(tmp_path):
    # A bridge can drive both detectors at once, the two boards stamping it up to 2 ticks apart: no direction, so both
    # fail (lick_crosstalk's ties)
    tied = CLEAN + [("LicketySplit-Left", 110.0, 1), ("LicketySplit-Right", 110.0 + 2 * 32e-6, 1),
                    ("LicketySplit-Left", 110.1, 0), ("LicketySplit-Right", 110.1, 0)]
    got = _verdicts(tmp_path, tied)
    for name, other in (SPOUTS, SPOUTS[::-1]):
        why, found = got[name]
        assert (found["linked"], found["linkedFrom"], found["linkedMedianMs"]) == (1, other, None)
        assert "(within 64 us)" in why


def test_the_other_spout_touched_later_than_the_window_is_not_linked(tmp_path):
    # A second spout touched 30 ms into the first's contact (past windowMs), or 2 ms after an 80 ms one ended, is a touch of its own
    late = CLEAN + _touches("LicketySplit-Right", [100 + (WINDOW_MS + 10) / 1000]) + \
        _touches("LicketySplit-Right", [100.5 + 0.08 + 0.002])
    assert _verdicts(tmp_path, late)["LicketySplit-Right"] == ("", {"touches": 7, "linked": 0, "linkedFrom": None,
                                                                     "linkedMedianMs": None})


@pytest.mark.parametrize("count, said", [(0, "0 touches"), (1, "1 touch"), (4, "4 touches")])
def test_a_spout_not_touched_enough_fails_saying_what_to_do(tmp_path, count, said):
    rows = _touches("LicketySplit-Left", [100 + 0.5 * k for k in range(5)]) + \
        _touches("LicketySplit-Right", [104 + 0.5 * k for k in range(count)])
    why, found = _verdicts(tmp_path, rows)["LicketySplit-Right"]
    assert found["touches"] == count
    assert why == f"{said} registered, 5 needed: touch this spout 5 times while the check runs, then Retest"


def test_no_file_fails_as_not_recorded(tmp_path):
    assert spout_touch.read(tmp_path) is None
    assert spout_touch.verdict("LicketySplit-Left", SPOUTS, None, WINDOW_MS, LIMITS["spoutTouch"]) == \
        ("the spouts' touches were not recorded: no LickTouches.csv in the check", {})


def test_the_rows_read_as_the_run_files_read(tmp_path):
    # The same contacts as lick_crosstalk reads from a run's register-32 files: on at a set bit, off at all clear
    found = spout_touch.read(write(tmp_path, [("LicketySplit-Left", 1.0, 1), ("LicketySplit-Left", 1.000032, 3),
                                              ("LicketySplit-Left", 1.1, 0), ("LicketySplit-Left", 2.0, 2)]))
    left = found["LicketySplit-Left"]
    assert left.on.tolist() == [1.0, 2.0] and left.off.tolist()[0] == pytest.approx(1.1) and left.off[-1] == float("inf")
    assert lick_crosstalk.contacts([(1.0, 1), (1.000032, 3), (1.1, 0), (2.0, 2)]).on.tolist() == left.on.tolist()


# ---- in the judge's record -----------------------------------------------------------------------------------------

ARENA_ROWS = [(d, m, v, "") for d in ("BehaviorBoard-Main", "TimestampGeneratorGen3-Main", *SPOUTS)
              for m, v in (("messages", "5250"), ("seconds", "5"))] + \
    [("Camera-Overhead", "frames", "250", ""), ("Camera-Overhead", "seconds", "5", "")]


def _arena(tmp_path, touches, only=None):
    """PINK-ACUTE's check (two spouts), its counts good, LickTouches.csv `touches` (None: none written): the detectors'
    entries."""
    from test_preflight import _raw, _tiles

    check = _raw(tmp_path, ARENA_ROWS)
    _tiles(check)
    if touches is None:
        spout_touch.path(check).unlink()
    else:
        write(check, touches)
    record = judge.judge(FIXTURES / "PINK-ACUTE.yml", check, THRESHOLDS, "PINK-ACUTE", "abc", only)
    json.dumps(record)
    return {d["device"]: d for d in record["devices"] if d["device"] in SPOUTS}, record["passed"]


def test_the_judge_holds_each_detector_to_its_touches(tmp_path):
    entries, passed = _arena(tmp_path / "clean", CLEAN)
    assert passed and entries["LicketySplit-Left"] == {"device": "LicketySplit-Left", "ok": True, "why": "", "touches": 5,
                                                       "linked": 0, "linkedFrom": None, "linkedMedianMs": None}
    entries, passed = _arena(tmp_path / "bridged", _bridged(0.00118))
    assert not passed and not entries["LicketySplit-Left"]["ok"] and not entries["LicketySplit-Right"]["ok"]
    assert entries["LicketySplit-Right"]["linkedFrom"] == "LicketySplit-Left"
    entries, passed = _arena(tmp_path / "none", None)
    assert not passed and {d["why"] for d in entries.values()} == {
        "the spouts' touches were not recorded: no LickTouches.csv in the check"}


def test_a_detector_that_does_not_count_fails_on_its_count_first(tmp_path):
    from test_preflight import _raw, _tiles

    check = _raw(tmp_path, [r for r in ARENA_ROWS if r[0] != "LicketySplit-Right"])
    _tiles(check)
    record = judge.judge(FIXTURES / "PINK-ACUTE.yml", check, THRESHOLDS, "PINK-ACUTE", "abc")
    right = next(d for d in record["devices"] if d["device"] == "LicketySplit-Right")
    assert right["why"] == "did not report" and "touches" not in right


def test_a_retest_of_one_detector_judges_it_against_every_spout_touched(tmp_path):
    # Retest Failed names the bridged detector alone; the part still records both, so the link is still seen
    entries, _ = _arena(tmp_path, _bridged(0.00118), only=["LicketySplit-Right"])
    assert list(entries) == ["LicketySplit-Right"] and entries["LicketySplit-Right"]["linked"] == 5


def test_the_wait_s_fewest_touches_pass_clean_and_fail_bridged(tmp_path):
    # 28 Dec 2026: the check ends at 5 contacts a spout. Clean, that passes; bridged, 5 left touches alone make 5 right
    # contacts, so the check ends there and both fail, though nobody touched the right
    lefts, rights = [100, 100.5, 101, 101.5, 102], [104, 104.5, 105, 105.5, 106]
    clean = _touches("LicketySplit-Left", lefts) + _touches("LicketySplit-Right", rights)
    assert {why for why, _ in _verdicts(tmp_path, clean).values()} == {""}
    bridged = _touches("LicketySplit-Left", lefts) + _touches("LicketySplit-Right", [t + 0.001 for t in lefts], hold=0.05)
    got = _verdicts(tmp_path, bridged)
    assert got["LicketySplit-Left"][0].startswith("5 of LicketySplit-Right's 5 contacts came with")
    assert got["LicketySplit-Right"][0].startswith("5 of its 5 contacts came with")


def test_a_retest_of_one_detector_with_the_other_spout_not_touched_fails(tmp_path):
    # Its bridge shows only while the other spout is touched; a full check says it on the other's own entry alone
    alone = _touches("LicketySplit-Right", [104, 104.5, 105, 105.5, 106])
    entries, _ = _arena(tmp_path / "retest", alone, only=["LicketySplit-Right"])
    assert entries["LicketySplit-Right"]["why"] == (
        "0 touches registered on LicketySplit-Left's spout, 5 needed to find a bridge: touch each spout 5 times while "
        "the check runs, then Retest")
    entries, _ = _arena(tmp_path / "full", alone)
    assert entries["LicketySplit-Right"]["ok"] and entries["LicketySplit-Left"]["why"].startswith("0 touches registered, 5")


# ---- a bridge fails both detectors of its pair, whichever the check was asked for (28 Dec 2026) ----------------------

LEFT, RIGHT = SPOUTS
FIVE = [100 + 0.5 * k for k in range(5)]


def _record(folder, touches, previous=None, only=None):
    """PINK-ACUTE's check of `touches`: its record, merged into `previous` for a retest, as the judge command does."""
    from test_preflight import _raw, _tiles

    check = _raw(folder, ARENA_ROWS)
    _tiles(check)
    write(check, touches)
    record = judge.judge(FIXTURES / "PINK-ACUTE.yml", check, THRESHOLDS, "PINK-ACUTE", "abc", only)
    if previous is not None:
        last = folder / "last.json"
        judge.write(previous, last)
        record = judge.retest(last, record)
    return record


def _echoing(touched, *echoes, lag_s=0.00118):
    """`touched`'s spout touched 5 times, each also registering on each of `echoes`' detectors."""
    return _touches(touched, FIVE) + [r for e in echoes for r in _touches(e, [t + lag_s for t in FIVE], hold=0.05)]


def _failed(record):
    return [d["device"] for d in record["devices"] if not d["ok"]]


@pytest.mark.parametrize("source, echo", [(LEFT, RIGHT), (RIGHT, LEFT)])
@pytest.mark.parametrize("lag_s", [0.00118, 0.0])  # coupled, and tied
def test_a_bridge_first_driven_in_a_retest_of_the_driving_spout_does_not_pass(tmp_path, source, echo, lag_s):
    # Water bridges source to echo. Full check: only echo's spout touched, so it passes and source has 0 touches; Retest
    # Failed names source alone, and its 5 touches all register on echo's detector, which that retest does not judge
    full = _record(tmp_path / "full", _touches(echo, FIVE))
    assert _failed(full) == [source] and not full["passed"]
    merged = _record(tmp_path / "retest", _echoing(source, echo, lag_s=lag_s), full, [source])
    assert not merged["passed"] and _failed(merged) == [source]
    assert "bridges the spouts" in next(d["why"] for d in merged["devices"] if d["device"] == source)
    # dried, and each spout touched: passes
    dried = _record(tmp_path / "dried", CLEAN, merged, [source])
    assert dried["passed"]


@pytest.mark.parametrize("source, echo", [(LEFT, RIGHT), (RIGHT, LEFT)])
def test_a_bridge_seen_in_the_full_check_fails_both_and_no_retest_passes_it_still_bridged(tmp_path, source, echo):
    # The mirror: only the driving spout touched first. Then a retest of either alone, or both, whichever is touched
    full = _record(tmp_path / "full", _echoing(source, echo))
    assert _failed(full) == SPOUTS
    both = _echoing(source, echo) + _touches(echo, [110 + t for t in FIVE])
    for i, (touches, only) in enumerate((t, o) for t in (_echoing(source, echo), _touches(echo, FIVE), both)
                                        for o in ([source], [echo], SPOUTS)):
        assert not _record(tmp_path / str(i), touches, full, only)["passed"], (i, only)


def test_a_bridge_both_ways_fails_whichever_spout_a_retest_names(tmp_path):
    both_ways = _echoing(LEFT, RIGHT) + [(d, t + 10, v) for d, t, v in _echoing(RIGHT, LEFT)]
    assert _failed(_record(tmp_path / "full", both_ways)) == SPOUTS
    for name in SPOUTS:
        assert _failed(_record(tmp_path / name, both_ways, only=[name])) == [name]


def test_an_unjudged_spout_s_echoes_are_not_its_touches():
    # maxLinked raised to let them by: what tests the bridge the other way is the other spout's own touches alone
    found = {name: lick_crosstalk.contacts(sorted((t, v) for d, t, v in _echoing(LEFT, RIGHT) if d == name)) for name in SPOUTS}
    why, _ = spout_touch.verdict(LEFT, SPOUTS, found, WINDOW_MS, {**LIMITS["spoutTouch"], "maxLinked": 9}, [LEFT])
    assert why.startswith(f"0 touches registered on {RIGHT}'s spout, 5 needed to find a bridge")


def test_with_three_detectors_a_bridge_fails_its_pair_and_any_retest_that_does_not_judge_it():
    third = "LicketySplit-Middle"
    names = [*SPOUTS, third]
    rows = _echoing(LEFT, RIGHT) + _touches(RIGHT, [10 + t for t in FIVE]) + _touches(third, [20 + t for t in FIVE])
    found = {name: lick_crosstalk.contacts(sorted((t, v) for d, t, v in rows if d == name)) for name in names}

    def failed(judged):
        return [n for n in judged if spout_touch.verdict(n, names, found, WINDOW_MS, LIMITS["spoutTouch"], judged)[0]]

    assert failed(names) == SPOUTS, "the third, touched and unlinked, passes where the pair fail themselves"
    for judged in ([LEFT], [RIGHT], [third], [LEFT, third]):
        assert failed(judged) == judged, "none passes on a check that shows a bridge its record would not say"
    assert failed([RIGHT, third]) == [RIGHT], "the bridged detector is judged, and says it"


# ---- one bouncing contact is one touch -------------------------------------------------------------------------------


def test_one_contact_bouncing_is_one_touch(tmp_path):
    bounce = _touches(LEFT, [100 + 0.004 * k for k in range(5)], hold=0.002) + _touches(RIGHT, [104 + 0.5 * k for k in range(5)])
    why, found = _verdicts(tmp_path, bounce)[LEFT]
    assert found["touches"] == 1 and why.startswith("1 touch registered, 5 needed")
    # and does not test the bridge for a retest of the other
    entries, _ = _arena(tmp_path / "retest", bounce, only=[RIGHT])
    assert entries[RIGHT]["why"].startswith(f"1 touch registered on {LEFT}'s spout, 5 needed")


COUNTS = [[part.strip() for part in line.split("|")] for line in
          (FIXTURES / "touch-counts.txt").read_text(encoding="utf-8").splitlines() if not line.startswith("#")]


@pytest.mark.parametrize("count, rows", [(n, rows) for n, _, rows in COUNTS], ids=[case for _, case, _ in COUNTS])
def test_touches_are_counted_by_the_rule_the_wait_counts_by(tmp_path, count, rows):
    # The C# wait is held to the same rows (WriteLickTouchesTests.cs): a touch starts minTouchGapMs or more after the last
    # contact's end, and an event stamped late or early keeps its place in the file and moves no other
    spout_touch.path(tmp_path).write_text("device,harpTime,value\n" + "".join(
        f"{LEFT},{row[1:]},{int(row[0] == '+')}\n" for row in rows.split()), encoding="utf-8")
    found = spout_touch.read(tmp_path)
    assert LIMITS["spoutTouch"]["minTouchGapMs"] == 100, "the rows are written for it"
    assert _judge(found)[LEFT][1]["touches"] == int(count)


@pytest.mark.parametrize("by", [1.0977, -1.1, -50, 9000])
@pytest.mark.parametrize("torn", range(len(CLEAN)))
def test_a_row_stamped_late_or_early_does_not_fail_a_good_rig(tmp_path, torn, by):
    rows = sorted(CLEAN, key=lambda r: r[1])
    body = "".join(f"{d},{t + (by if i == torn else 0):.6f},{v}\n" for i, (d, t, v) in enumerate(rows))
    spout_touch.path(tmp_path).write_text("device,harpTime,value\n" + body, encoding="utf-8")
    assert [(why, out["touches"]) for why, out in _judge(spout_touch.read(tmp_path)).values()] == [("", 5)] * 2


def test_an_echo_and_its_bounces_are_not_touches():
    # The gap is held over every contact, echoes among them, as the wait holds it: what bounces after an echo is no touch
    rows = _echoing(LEFT, RIGHT, lag_s=0.0143) + _touches(RIGHT, [t + 0.08 for t in FIVE], hold=0.01)
    found = {n: lick_crosstalk.contacts(sorted((t, v) for d, t, v in rows if d == n)) for n in SPOUTS}
    assert (_judge(found)[RIGHT][1]["touches"], _judge(found)[RIGHT][1]["linked"]) == (0, 5)
