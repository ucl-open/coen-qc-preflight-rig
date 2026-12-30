"""The masking light's flashes as the Zapit camera saw them (coen_qc_preflight_rig.masking_light)."""

import re
from pathlib import Path

import pytest
import yaml

from coen_qc_preflight_rig import judge, masking_light, rig

ROOT = Path(__file__).parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
LIMITS = yaml.safe_load((ROOT / "config" / "thresholds.yml").read_text(encoding="utf-8"))["maskingLight"] | {"fails": True}
HALF, HALVES = masking_light.HALF_SECONDS, masking_light.HALVES


def write(check, light, dark=20.0, drift=0.0, fps=30.0, lag=0.165):
    """The check's MaskingLight.csv: `light` (the rise when lit) by the half, seen `lag` s late."""
    rows = ["seconds,half,on,mean"]
    for i in range(int(HALF * HALVES * fps)):
        t = i / fps
        k, seen = int(t / HALF), int(max(t - lag, 0) / HALF)
        rows.append(f"{t:.4f},{k},{k % 2},{dark + drift * t + light(seen):.4f}")
    masking_light.path(check).write_text("\n".join(rows) + "\n", encoding="utf-8")


def write_good(check):
    write(check, lambda k: 1.1 * (k % 2))


def test_the_flashes_are_the_workflow_s():
    cs = (ROOT / "src" / "TaskLogic" / "Preflight.cs").read_text(encoding="utf-8")
    assert float(re.search(r"HalfSeconds = ([\d.]+);", cs)[1]) == HALF
    assert 2 * int(re.search(r"int Count = (\d+);", cs)[1]) + 1 == HALVES
    assert LIMITS["settleMs"] < 1000 * HALF


def test_every_flash_seen_passes_through_a_drift_of_the_room(tmp_path):
    write(tmp_path, lambda k: 1.1 * (k % 2), drift=2.0)
    why, found = masking_light.verdict(tmp_path, LIMITS)
    assert why == "" and found["maskingLight"]["seen"] == 5
    assert found["maskingLight"]["rises"] == pytest.approx([1.1] * 5, abs=0.02)


@pytest.mark.parametrize("light, seen", [(lambda k: 0.0, 0), (lambda k: 1.1, 0), (lambda k: 1.1 * (k in (1, 3)), 2),
                                         (lambda k: -1.1 * (k % 2), 0)])
def test_a_light_that_stays_off_or_on_or_misses_a_flash_fails(tmp_path, light, seen):
    write(tmp_path, light)
    why, found = masking_light.verdict(tmp_path, LIMITS)
    assert why.startswith(f"the masking light was seen in {seen} of 5 flashes") and found["maskingLight"]["seen"] == seen


def test_no_file_and_no_frames_say_so(tmp_path):
    assert masking_light.verdict(tmp_path, LIMITS)[0] == "the masking light was not tested: no MaskingLight.csv in the check"
    masking_light.path(tmp_path).write_text("seconds,half,on,mean\n0.01,0,0,20\n", encoding="utf-8")
    assert "sent no frames" in masking_light.verdict(tmp_path, LIMITS)[0]


def test_only_a_rig_whose_wiring_has_the_line_is_held_to_it(tmp_path):
    assert masking_light.wired(rig.load(FIXTURES / "BLUE-OPTO-2.yml"))
    assert not masking_light.wired(rig.load(FIXTURES / "GREEN-DOME-1.yml"))


def test_the_zapit_camera_fails_when_its_light_is_not_seen(tmp_path):
    from test_preflight import THRESHOLDS, _raw

    limits = tmp_path / "thresholds.yml"
    limits.write_text(yaml.safe_dump(yaml.safe_load(THRESHOLDS.read_text(encoding="utf-8")) | {"maskingLight": LIMITS}), encoding="utf-8")
    check = _raw(tmp_path, [("Camera-Zapit", "frames", "300", ""), ("Camera-Zapit", "seconds", "10", "")])
    judged = lambda: judge.judge(FIXTURES / "BLUE-OPTO-2.yml", check, limits, "BLUE-OPTO-2", "abc", ["Camera-Zapit"])  # noqa: E731
    assert judged()["passed"] and judged()["devices"][0]["maskingLight"]["seen"] == 5
    write(check, lambda k: 0.0)
    assert not judged()["passed"] and "seen in 0 of 5 flashes" in judged()["devices"][0]["why"]


def test_a_threshold_not_yet_set_records_the_light_and_fails_nothing(tmp_path):
    write(tmp_path, lambda k: 0.0)
    why, found = masking_light.verdict(tmp_path, LIMITS | {"fails": False})
    assert why == "" and found["maskingLight"]["seen"] == 0 and "0 of 5 flashes" in found["maskingLight"]["why"]
