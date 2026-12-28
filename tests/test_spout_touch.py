"""The water bridge check (spout_touch): with no mouse, the check waits for the person at the rig to touch each spout; a touch on one spout that also registers on the other is water or a wire bridging them (BLUE-OPTO-2, 16 to 23 Dec
2026), judged on the check's LickTouches.csv as Preflight.cs WriteLickTouches writes it."""

import json
from pathlib import Path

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
    found = spout_touch.read(write(tmp_path, rows))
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
    assert got["LicketySplit-Left"][0] == "", "the left is touched, and drives the other"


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


def test_the_other_spout_touched_later_than_the_window_or_after_the_contact_is_not_linked(tmp_path):
    # A second spout touched 30 ms into the first's contact (past windowMs), or 2 ms after it ended, is a touch of its own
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
              for m, v in (("messages", "120"), ("seconds", "5"))] + \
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
    assert not passed and entries["LicketySplit-Left"]["ok"] and not entries["LicketySplit-Right"]["ok"]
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
    # contacts, so the check ends there and the right fails, though nobody touched it
    lefts, rights = [100, 100.5, 101, 101.5, 102], [104, 104.5, 105, 105.5, 106]
    clean = _touches("LicketySplit-Left", lefts) + _touches("LicketySplit-Right", rights)
    assert {why for why, _ in _verdicts(tmp_path, clean).values()} == {""}
    bridged = _touches("LicketySplit-Left", lefts) + _touches("LicketySplit-Right", [t + 0.001 for t in lefts], hold=0.05)
    got = _verdicts(tmp_path, bridged)
    assert got["LicketySplit-Left"][0] == "" and got["LicketySplit-Right"][0].startswith("5 of its 5 contacts came with")


def test_a_retest_of_one_detector_with_the_other_spout_not_touched_fails(tmp_path):
    # Its bridge shows only while the other spout is touched; a full check says it on the other's own entry alone
    alone = _touches("LicketySplit-Right", [104, 104.5, 105, 105.5, 106])
    entries, _ = _arena(tmp_path / "retest", alone, only=["LicketySplit-Right"])
    assert entries["LicketySplit-Right"]["why"] == (
        "0 touches registered on LicketySplit-Left's spout, 5 needed to find a bridge: touch each spout 5 times while "
        "the check runs, then Retest")
    entries, _ = _arena(tmp_path / "full", alone)
    assert entries["LicketySplit-Right"]["ok"] and entries["LicketySplit-Left"]["why"].startswith("0 touches registered, 5")
