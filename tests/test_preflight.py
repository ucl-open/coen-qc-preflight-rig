"""The lab rig model on real rig.yml files (each rig's K:\\config\\machines\\<RIG>\\rig.yml, every rig that has a complete one), the plan, and the judge."""

from pathlib import Path

import pydantic
import pytest
import yaml
from open_rigs.components import Microphone

from coen_qc_preflight_rig import judge, plan, rig

FIXTURES = Path(__file__).parent / "fixtures"
THRESHOLDS = Path(__file__).parents[1] / "config" / "thresholds.yml"
DOME = ["BehaviorBoard-Main", "TimestampGeneratorGen3-Main", "StepperDriver-A", "StepperDriver-B",
        "LicketySplit-Left", "LicketySplit-Right", "Camera-Face", "Camera-Pupil", "Camera-Body",
        "SpeakerArray", "Projector"]
DOMES = ["GREEN-DOME-1", "GREEN-DOME-2", "BLUE-OPTO-1", "BLUE-OPTO-2"]
BBOXES = ["BBOX-1"]  # BBOX-2's still has CHANGE-ME for its board and camera
ZAPIT_DOME = DOME[:9] + ["Camera-Zapit"] + DOME[9:]  # BLUE-OPTO-2: its camera: zapit: entry is one more camera


@pytest.mark.parametrize("name", DOMES)
def test_a_dome_plans_every_device(name):
    assert [d.name for d in plan.plan(rig.load(FIXTURES / f"{name}.yml"))] == (ZAPIT_DOME if name == "BLUE-OPTO-2" else DOME)


@pytest.mark.parametrize("name", DOMES + BBOXES)
def test_a_fixture_is_a_valid_lab_rig(name):
    from open_rigs.rigs.lab_rig import LabRig

    LabRig.model_validate(yaml.safe_load((FIXTURES / f"{name}.yml").read_text(encoding="utf-8")))


@pytest.mark.parametrize("name", BBOXES)
def test_a_bbox_plans_its_board_and_camera_only(name):
    assert [d.name for d in plan.plan(rig.load(FIXTURES / f"{name}.yml"))] == ["BehaviorBoard-Main", "Camera-Overhead"]


def test_absent_sections_are_fine(tmp_path):
    f = tmp_path / "rig.yml"
    f.write_text("rootPath: C:\\x\n", encoding="utf-8")
    assert plan.plan(rig.load(f)) == []


def test_a_key_the_lab_rig_model_lacks_is_refused_as_every_workflow_refuses_it(tmp_path):
    f = tmp_path / "rig.yml"
    f.write_text("rootPath: C:\\x\nsomethingNew: { a: 1 }\n", encoding="utf-8")
    with pytest.raises(pydantic.ValidationError, match="somethingNew"):
        rig.load(f)


def test_a_wrong_device_entry_is_refused(tmp_path):
    data = yaml.safe_load((FIXTURES / "BBOX-1.yml").read_text(encoding="utf-8"))
    del data["behaviorBoard"]["main"]["portName"]
    f = tmp_path / "rig.yml"
    f.write_text(yaml.safe_dump(data), encoding="utf-8")
    with pytest.raises(pydantic.ValidationError, match="portName"):
        rig.load(f)


def _raw(tmp_path, rows):
    f = tmp_path / "raw.csv"
    f.write_text("device,measure,value,detail\n" + "".join(",".join(r) + "\n" for r in rows), encoding="utf-8")
    return f


GOOD_BBOX = [("BehaviorBoard-Main", "messages", "120", ""), ("BehaviorBoard-Main", "seconds", "5", ""),
            ("Camera-Overhead", "frames", "250", ""), ("Camera-Overhead", "seconds", "5", "")]


def _judge(tmp_path, rows):
    return judge.judge(FIXTURES / "BBOX-1.yml", _raw(tmp_path, rows), THRESHOLDS, "BBOX-1", "abc")


def test_a_bbox_that_works_passes(tmp_path):
    record = _judge(tmp_path, GOOD_BBOX)
    assert record["passed"], record
    assert record["rigYmlSha256"] and record["checkCommit"] == "abc"


def test_a_device_that_did_not_open_fails_with_its_message(tmp_path):
    rows = GOOD_BBOX[:2] + [("Camera-Overhead", "error", "", "The camera 23201539 was not found")]
    record = _judge(tmp_path, rows)
    assert not record["passed"]
    assert record["devices"][1] == {"device": "Camera-Overhead", "ok": False, "why": "The camera 23201539 was not found"}


def test_a_device_that_did_not_report_fails(tmp_path):
    assert _judge(tmp_path, GOOD_BBOX[:2])["devices"][1]["why"] == "did not report"


def test_a_slow_camera_fails(tmp_path):
    rows = GOOD_BBOX[:2] + [("Camera-Overhead", "frames", "200", ""), ("Camera-Overhead", "seconds", "5", "")]
    assert _judge(tmp_path, rows)["devices"][1]["why"] == "40.0 frames/s, 49.0 needed"


def test_a_camera_is_judged_by_the_trigger_its_wiring_line_names(tmp_path):
    # A camera on DO1 runs at trigger1Frequency (OpenRigs.Devices CameraTrigger), not the board's trigger0Frequency.
    data = yaml.safe_load((FIXTURES / "BBOX-1.yml").read_text(encoding="utf-8"))
    board = data["behaviorBoard"]["main"]
    board["wiring"] = {"DO1": {"device": "CameraTrigger", "targets": ["Camera-Overhead"]}}
    board["cameraTriggerController"].update(trigger0Enabled=False, trigger1Enabled=True, trigger1Frequency=30)
    f = tmp_path / "rig.yml"
    f.write_text(yaml.safe_dump(data), encoding="utf-8")
    rows = GOOD_BBOX[:2] + [("Camera-Overhead", "frames", "150", ""), ("Camera-Overhead", "seconds", "5", "")]
    record = judge.judge(f, _raw(tmp_path, rows), THRESHOLDS, "BBOX-1", "abc")
    assert record["passed"], record


def test_a_device_rig_yml_does_not_declare_fails(tmp_path):
    record = _judge(tmp_path, GOOD_BBOX + [("StepperDriver-A", "messages", "5", "")])
    assert not record["passed"]
    assert record["devices"][-1]["why"] == "checked, but rig.yml does not declare it"


SOUNDS = {"left": "2", "right": "2", "centre": "2"}  # GREEN-DOME-1's speakers, each sent its test sound twice


def _dome(tmp_path, projection, person="1", sounds=SOUNDS):
    rows = [(d, "messages", "9", "") for d in DOME[:6]] + \
           [(d, m, v, "") for d in DOME[6:9] for m, v in (("frames", "250"), ("seconds", "5"))] + \
           [("SpeakerArray", f"sounds:{s}", n, "") for s, n in sounds.items()] + [("SpeakerArray", "person", person, "")] + \
           [("Projector", m, v, "") for m, v in projection]
    record = judge.judge(FIXTURES / "GREEN-DOME-1.yml", _raw(tmp_path, rows), THRESHOLDS, "GREEN-DOME-1", "abc")
    return {d["device"]: d["why"] for d in record["devices"] if not d["ok"]}


PROJECTED = [("frames", "300"), ("seconds", "5"), ("person", "1")]


def test_a_section_a_person_confirms(tmp_path):
    assert _dome(tmp_path, [("frames", "300"), ("seconds", "5"), ("person", "0")]) == \
        {"Projector": "not confirmed by the person"}
    assert _dome(tmp_path, PROJECTED) == {}


def test_speakers_not_heard_fail(tmp_path):
    assert _dome(tmp_path, PROJECTED, person="0") == {"SpeakerArray": "not confirmed by the person"}


def test_speakers_the_mixer_was_sent_no_test_sound_fail_whatever_the_person_says(tmp_path):
    # Pip, 15 Nov 2026: evidence plus person. The workflow counts the test sounds the mixer is sent for each rig.yml
    # speaker (SpeakerArray,sounds:<speaker>,n); a speaker sent none fails before, and regardless of, the person's Yes.
    none = "test sounds sent to the mixer: left 0, right 0, centre 0, 1 each needed"
    assert _dome(tmp_path, PROJECTED, sounds={"left": "0", "right": "0", "centre": "0"}) == {"SpeakerArray": none}
    assert _dome(tmp_path, PROJECTED, sounds={}) == {"SpeakerArray": none}  # a workflow from before the count
    assert _dome(tmp_path, PROJECTED, sounds={"left": "3", "right": "1"}) == \
        {"SpeakerArray": "test sounds sent to the mixer: centre 0, 1 each needed"}
    # With every speaker sent one, the person's answer decides, as before.
    assert _dome(tmp_path, PROJECTED, sounds={"left": "1", "right": "1", "centre": "1"}) == {}
    assert _dome(tmp_path, PROJECTED, person="0", sounds={"left": "1", "right": "1", "centre": "1"}) == \
        {"SpeakerArray": "not confirmed by the person"}


def test_a_slow_projector_fails_whatever_the_person_says(tmp_path):
    assert _dome(tmp_path, [("frames", "50"), ("seconds", "5"), ("person", "1")]) == \
        {"Projector": "10.0 frames/s drawn, 55 needed"}


ZAPIT_PFS = FIXTURES / "calibration" / "Zapit-Experiment.pfs"  # BLUE-OPTO-2's: TriggerMode Off, 30.0003 Hz


def _opto(tmp_path, zapit, rig_yml=FIXTURES / "BLUE-OPTO-2.yml"):
    """BLUE-OPTO-2's failed devices, every other device passing; zapit: Camera-Zapit's (measure, value) rows."""
    rows = [(d, "messages", "9", "") for d in DOME[:6]] + \
           [(d, m, v, "") for d in DOME[6:9] for m, v in (("frames", "250"), ("seconds", "5"))] + \
           [("Camera-Zapit", m, v, "") for m, v in zapit] + \
           [("SpeakerArray", f"sounds:{s}", n, "") for s, n in SOUNDS.items()] + [("SpeakerArray", "person", "1", "")] + \
           [("Projector", m, v, "") for m, v in PROJECTED]
    record = judge.judge(rig_yml, _raw(tmp_path, rows), THRESHOLDS, "BLUE-OPTO-2", "abc")
    return {d["device"]: d["why"] for d in record["devices"] if not d["ok"]}


def test_the_zapit_camera_is_one_row_from_the_camera_list():
    names = [d.name for d in plan.plan(rig.load(FIXTURES / "BLUE-OPTO-2.yml"))]
    assert names.count("Camera-Zapit") == 1
    assert "Camera-Zapit" not in [d.name for d in plan.plan(rig.load(FIXTURES / "BLUE-OPTO-1.yml"))]  # no entry, no row


def test_the_free_running_zapit_camera_is_held_to_90_percent_of_its_pfs_rate(tmp_path):
    # No CameraTrigger line names it: 0.90 x 30.0003 Hz (AcquisitionFrameRate) = 27.0003 frames/s.
    assert _opto(tmp_path, [("frames", "271"), ("seconds", "10")]) == {}
    assert _opto(tmp_path, [("frames", "269"), ("seconds", "10")]) == {"Camera-Zapit": "26.9 frames/s, 27.0 needed"}


def test_a_zapit_camera_that_sends_nothing_fails(tmp_path):
    assert _opto(tmp_path, []) == {"Camera-Zapit": "did not report"}
    assert _opto(tmp_path, [("frames", "0"), ("seconds", "5")]) == {"Camera-Zapit": "no frames"}
    assert _opto(tmp_path, [("error", "")]) == {"Camera-Zapit": "failed"}


M9 = "Camera-Zapit runs free but calibration/Zapit-Experiment.pfs gives no AcquisitionFrameRate to judge by"


@pytest.mark.parametrize("pfs", [None, "not a pfs\n", "triggered"])
def test_a_free_running_camera_without_a_readable_rate_fails(tmp_path, pfs):
    # The .pfs resolves against the folder of the rig.yml the judge reads: missing, not a .pfs, or not free running.
    folder = tmp_path / "rig"
    (folder / "calibration").mkdir(parents=True)
    rig_yml = folder / "rig.yml"
    rig_yml.write_bytes((FIXTURES / "BLUE-OPTO-2.yml").read_bytes())
    if pfs == "triggered":
        text = ZAPIT_PFS.read_text(encoding="utf-8").replace("TriggerMode\t{TriggerSelector=FrameStart}\tOff", "TriggerMode\t{TriggerSelector=FrameStart}\tOn")
        assert "\tOn" in text
        (folder / "calibration" / "Zapit-Experiment.pfs").write_text(text, encoding="utf-8")
    elif pfs:
        (folder / "calibration" / "Zapit-Experiment.pfs").write_text(pfs, encoding="utf-8")
    assert _opto(tmp_path, [("frames", "300"), ("seconds", "10")], rig_yml) == {"Camera-Zapit": M9}


def test_a_zapit_camera_a_trigger_line_names_is_held_to_the_trigger(tmp_path):
    # Named on DO0 (50 Hz), it is judged as any triggered camera: 0.98 x 50.
    data = yaml.safe_load((FIXTURES / "BLUE-OPTO-2.yml").read_text(encoding="utf-8"))
    data["behaviorBoard"]["main"]["wiring"]["DO0"]["targets"].append("Camera-Zapit")
    rig_yml = tmp_path / "rig.yml"
    rig_yml.write_text(yaml.safe_dump(data), encoding="utf-8")
    assert _opto(tmp_path, [("frames", "271"), ("seconds", "10")], rig_yml) == {"Camera-Zapit": "27.1 frames/s, 49.0 needed"}


def test_the_record_is_dated_by_the_raw_file(tmp_path):
    import os
    from datetime import datetime, timezone

    raw = _raw(tmp_path, GOOD_BBOX)
    then = datetime(2026, 11, 6, 9, 0, tzinfo=timezone.utc).timestamp()
    os.utime(raw, (then, then))
    record = judge.judge(FIXTURES / "BBOX-1.yml", raw, THRESHOLDS, "BBOX-1", "abc")
    assert record["at"] == "2026-11-06T09:00:00+00:00"


def test_check_commit_is_the_last_change_to_src_or_config():
    repo = Path(__file__).parents[1]
    import subprocess

    want = subprocess.run(["git", "-C", str(repo), "log", "-1", "--format=%H", "--", "src", "config",
                           ":(exclude)src/Extensions.csproj"], capture_output=True, text=True).stdout.strip()
    assert want and judge.check_commit(repo) == want
    assert judge.check_commit(repo / "no-such-folder") == ""


def test_check_commit_ignores_a_csproj_bump(tmp_path):
    """P3Q-M1: the lab's package bumps rewrite only src/Extensions.csproj, and leave a pass standing."""
    import os
    import subprocess

    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}

    def git(*args):
        subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True, env=env)

    git("init", "-q")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.bonsai").write_text("a")
    git("add", ".")
    git("commit", "-qm", "check")
    made = judge.check_commit(tmp_path)
    (tmp_path / "src" / "Extensions.csproj").write_text("packages")
    git("add", ".")
    git("commit", "-qm", "packages")
    assert made and judge.check_commit(tmp_path) == made


# The microphone (lib-open-rigs PR #36's Microphone-UltraMic): judged on its own until the lib pin includes it in plan().
ULTRAMIC = plan.Planned("microphone", "ultraMic",
                        Microphone(deviceName="Microphone (UltraMic 192K 16 bi", sampleRate=192000, bufferLengthMs=100))
MIC_LIMITS = yaml.safe_load(THRESHOLDS.read_text(encoding="utf-8"))["microphone"]
BUFFERS = {"buffers": ("50", ""), "seconds": ("5", "")}  # 10 a second, as bufferLengthMs 100 gives


def _mic(folder, burst=None, measures=BUFFERS, age_s=30):
    """The verdict on burst (copied in as folder's raw-Microphone-UltraMic.wav) beside a raw file closed age_s after it."""
    import os
    import shutil

    raw = folder / "raw.csv"
    wav = judge.burst_path(raw, "Microphone-UltraMic")
    if burst is not None and burst != wav:
        shutil.copy(burst, wav)
    raw.write_text("device,measure,value,detail\n", encoding="utf-8")
    if wav.is_file():
        then = raw.stat().st_mtime - age_s
        os.utime(wav, (then, then))
    return judge.device_verdict(ULTRAMIC, measures, MIC_LIMITS, None, raw)


def _wav(folder, samples, rate=192000, channels=1):
    import wave

    import numpy as np

    f = folder / "raw-Microphone-UltraMic.wav"
    with wave.open(str(f), "wb") as w:
        w.setnchannels(channels), w.setsampwidth(2), w.setframerate(rate)
        w.writeframes(np.asarray(samples, "<i2").tobytes())
    return f


def _noise(seconds=2.0):
    import numpy as np

    return np.random.default_rng(0).normal(0, 300, int(seconds * 192000))  # white to 96 kHz, well above the floor


def test_the_burst_sits_beside_the_raw_rows():
    assert judge.burst_path(Path("C:/x/preflight/raw.csv"), "Microphone-UltraMic") == Path("C:/x/preflight/raw-Microphone-UltraMic.wav")


def test_a_mic_opened_in_exclusive_mode_passes(tmp_path):
    # GREEN-DOME-1, 2 Dec 2026: 2 s from the middle of a 10 s capture through WASAPI exclusive, room noise only.
    assert _mic(tmp_path, FIXTURES / "microphone-exclusive.wav") == ""


def test_a_mic_through_windows_48_khz_shared_path_fails_for_nothing_above_24_khz(tmp_path):
    # The same mic and room through Bonsai.Audio AudioCapture: labelled 192 kHz, flat at the 16-bit floor above 24 kHz.
    why = _mic(tmp_path, FIXTURES / "microphone-openal.wav")
    assert why.startswith("nothing above 24 kHz: 24-40 kHz "), why


def test_synthetic_broadband_noise_passes(tmp_path):
    assert _mic(tmp_path, _wav(tmp_path, _noise())) == ""


def test_silence_fails(tmp_path):
    import numpy as np

    assert _mic(tmp_path, _wav(tmp_path, np.zeros(2 * 192000))).startswith("silent: ")


def test_too_few_buffers_fail(tmp_path):
    good = FIXTURES / "microphone-exclusive.wav"
    assert _mic(tmp_path, good, {"buffers": ("48", ""), "seconds": ("5", "")}) == "9.6 buffers/s, 9.8 needed"
    assert _mic(tmp_path, good, {"error": ("", "in use")}) == "in use"


def test_a_missing_burst_or_the_wrong_channels_fail(tmp_path):
    import numpy as np

    assert _mic(tmp_path) == "no burst recorded beside the raw rows"
    stereo = _wav(tmp_path, np.zeros(4 * 192000), channels=2)
    assert _mic(tmp_path, stereo) == "recorded 2 channel, 16 bit; 1 channel, 16 bit needed"


def test_a_24_bit_or_float_burst_fails_as_its_format_not_as_short(tmp_path):
    import struct
    import wave

    wav = judge.burst_path(tmp_path / "raw.csv", "Microphone-UltraMic")
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1), w.setsampwidth(3), w.setframerate(192000)
        w.writeframes(bytes(3 * 2 * 192000))
    assert _mic(tmp_path, wav) == "recorded 1 channel, 24 bit; 1 channel, 16 bit needed"
    data = bytes(4 * 2 * 192000)  # IEEE float (format 3), which the wave module cannot read
    wav.write_bytes(b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 3, 1, 192000, 768000, 4, 32)
                    + b"data" + struct.pack("<I", len(data)) + data)
    assert _mic(tmp_path, wav).startswith("burst is not 16-bit PCM: ")


def test_a_short_burst_fails_as_short_not_as_no_ultrasound(tmp_path):
    # A run stopped early, or a writer that failed: 0.5 s of good noise.
    assert _mic(tmp_path, _wav(tmp_path, _noise(0.5))) == "burst too short: 0.50 s, 1.80 needed"


def test_an_earlier_run_s_burst_fails(tmp_path):
    assert _mic(tmp_path, _wav(tmp_path, _noise()), age_s=3 * 3600) == \
        "burst is from an earlier run: 180 min older than the raw rows, 60 at most"


def test_the_floor_is_rounding_noise():
    import numpy as np

    from coen_qc_preflight_rig import microphone

    # Uniform rounding error (variance 1/12) measures at the analytic floor, within a few tenths of a dB.
    x = np.random.default_rng(1).uniform(-0.5, 0.5, 4 * 192000)
    b = microphone.Burst(192000, 1, 16, x)
    assert abs(microphone.band_db(b) - microphone.floor_db()) < 0.3
    assert abs(microphone.level_db(b)) < 0.1
