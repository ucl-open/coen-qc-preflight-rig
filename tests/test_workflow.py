"""Each rig kind's preflight against the lab's rules for a workflow's hardware (coen_rigs.rigs.workflow_lint): the domes'
(src\\dome.bonsai, DomeHardware) and the behaviour boxes' (src\\bbox.bonsai, BBoxHardware), each its rig list, the lab's
check (CoenRigs.Devices PreflightChecks) and its task file, never a device opened by hand (Pip, 16 Nov 2026)."""

import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
import yaml
from coen_rigs.rigs import workflow_lint as lint

ROOT = Path(__file__).parents[1]
W, XSI = lint.W, lint.XSI
DOME = ["TimestampGeneratorGen3-Main", "BehaviorBoard-Main", "LicketySplit-Left", "LicketySplit-Right",
        "StepperDriver-A", "StepperDriver-B", "Camera-Face", "Camera-Pupil", "Camera-Body"]
# Each workflow: its rig list, the devices it drives, its task file.
KINDS = {
    "dome.bonsai": ("DomeHardware", DOME, "task-dome.yml"),
    "bbox.bonsai": ("BBoxHardware", ["BehaviorBoard-Main", "Camera-Overhead"], "task-bbox.yml"),
}
# The rig lists and their taps as include paths, written whole so the move to lib-coen-rigs moves them by its table.
RIG_LIST_PATHS = {
    "DomeHardware": "CoenRigs.Blocks:DomeHardware.bonsai",
    "DomeHardwareTaps": "CoenRigs.Blocks:DomeHardwareTaps.bonsai",
    "BBoxHardware": "CoenRigs.Blocks:BBoxHardware.bonsai",
    "BBoxHardwareTaps": "CoenRigs.Blocks:BBoxHardwareTaps.bonsai",
}


@pytest.fixture(params=KINDS, scope="module")
def wf(request):
    return lint.Workflow(ROOT, request.param)


def test_the_hardware_is_the_rig_kind_s_list(wf):
    rig_list, devices, _ = KINDS[wf.file]
    assert lint.hardware_problems(wf) == []
    assert f'Path="{RIG_LIST_PATHS[rig_list]}"' in wf.text
    assert [name for name, _ in lint.required_devices(wf)] == devices


def test_no_device_is_opened_by_hand(wf):
    # The pieces open every device (Pip, 16 Nov 2026); the preflight's own C# only writes into their Commands subjects.
    assert lint.hand_opened_devices(wf) == []
    assert 'Path="CoenRigs.Audio:SpeakerMixer.bonsai"' not in wf.text  # the rig list's mixer, never a second


def test_every_device_is_counted_by_the_rig_list_s_taps(wf):
    # The rig list's taps include (DomeHardwareTaps, BBoxHardwareTaps) taps each piece's data, and the dome's
    # projector frames, into DeviceTicks.
    assert lint.preflight_tap_problems(wf) == []
    assert f'Path="{RIG_LIST_PATHS[KINDS[wf.file][0] + "Taps"]}"' in wf.text


def test_the_check_is_the_lab_s_with_no_experiment_folder(wf):
    assert wf.text.count(f'Path="{lint.PREFLIGHT_CHECKS}"') == 1
    assert lint.no_experiment_folder_problems(wf) == []
    assert lint.undeclared_commands(wf) == [] and lint.declared_twice(wf) == []
    assert ("PreflightChecks", "command", "Confirm") in lint.control_declarations(wf)


def test_its_task_file_is_the_rig_kind_s(wf):
    _, _, task = KINDS[wf.file]
    (checks,) = [e for e in wf.root.iter(W + "Expression") if e.get("Path") == lint.PREFLIGHT_CHECKS]
    assert checks.findtext(W + "TaskPath") == f"..\\config\\{task}"
    doc = yaml.safe_load((ROOT / "config" / task).read_text(encoding="utf-8"))
    assert set(doc) == {"countSeconds", "questions"} and 1 <= doc["countSeconds"] <= 60
    # Nothing is asked of the person (Pip, 13 Dec 2026): the microphone hears the speakers, the photodiode sees the
    # projector's square; the judge holds no kind to a person's answer.
    assert doc["questions"] == {}
    thresholds = yaml.safe_load((ROOT / "config" / "thresholds.yml").read_text(encoding="utf-8"))
    assert not [k for k, v in thresholds.items() if "personConfirms" in v]


def test_a_stop_ends_headless_bonsai_even_when_its_teardown_is_held_up(wf):
    # GREEN-DOME-2, 15 Nov 2026: End Testing's stop at the speaker question left Bonsai running until the agent's kill
    # 30 s later. CoenRigs.Control's EndAfterStop ends it 2 s after the stop, a source of its own.
    assert wf.text.count("orcl:EndAfterStop") == 1 and "<orcl:GraceSeconds>2</orcl:GraceSeconds>" in wf.text


def _group(wf, name):
    group = next(e for e in wf.root.iter(W + "Expression") if e.findtext(W + "Name") == name)
    return group, *lint.nodes_and_edges(group.find(W + "Workflow"))


def _combinator(node) -> str:
    return node.find(W + "Combinator").get(XSI) if node.find(W + "Combinator") is not None else ""


def test_each_speaker_s_burst_is_sent_once_at_go_and_counted():
    # Pip, 13 Dec 2026: the microphone decides, no person asked. Every speaker's sound goes to the mixer once at Go (no
    # question, no Confirm); each sound past the rig list's SpeakerMixer (MixerStimulusSounds) is still counted per rig.yml
    # speaker into PreflightChecks' SpeakerSounds, the live devices metric; each at the lab's default level.
    wf = lint.Workflow(ROOT, "dome.bonsai")
    group, nodes, edges = _group(wf, "SpeakerTest")
    (count,) = [i for i, n in enumerate(nodes) if _combinator(n) == "p1:CountSpeakerSounds"]
    fed = {label: nodes[a].findtext(W + "Name") for a, b, label in edges if b == count}
    assert fed == {"Source1": "MixerStimulusSounds", "Source2": "RigConfigs"}
    assert [nodes[b].findtext(W + "Name") for a, b, _ in edges if a == count] == ["SpeakerSounds"]
    text = ET.tostring(group, encoding="unicode")
    # -30 dBFS RMS is measured outside the silent part (lib SoundLevel rule, Nov 2026), so the workflow value stays -30.
    assert text.count(":SpeakerBuffer") == 1 and "LevelDbfs>-30<" in text
    assert "Prompt" not in text and "Confirms" not in text and "rx:Timer" not in text
    (send,) = [i for i, n in enumerate(nodes) if n.findtext(W + "Name") == "StimulusSounds"]
    (zip_,) = [i for i, n in enumerate(nodes) if _combinator(n) == "rx:Zip" and any(b == i and nodes[a].findtext(W + "Name") == "TestSounds" for a, b, _ in edges)]
    (take,) = [a for a, b, label in edges if b == zip_ and label == "Source1"]
    assert _combinator(nodes[take]) == "rx:Take" and nodes[take].findtext(".//" + "{clr-namespace:Bonsai.Reactive;assembly=Bonsai.Core}Count") == "1"
    assert [nodes[a].findtext(W + "Name") for a, b, _ in edges if b == take] == ["SpeakerArrayGo"]
    assert send > zip_


def test_the_slots_are_the_judge_s():
    # The judge's schedule (coen_qc_preflight_rig.speakers) is SpeakerTest's: a BURST_MS tone at TONE_HZ, then the rest of
    # the slot silent, at 48 kHz.
    from coen_qc_preflight_rig import speakers

    _, nodes, _ = _group(lint.Workflow(ROOT, "dome.bonsai"), "SpeakerTest")
    dsp = "{clr-namespace:Bonsai.Dsp;assembly=Bonsai.Dsp}"
    tone, silence = [n for n in nodes if _combinator(n) == "dsp:FunctionGenerator"]
    rate = int(tone.findtext(f".//{dsp}SampleRate"))
    assert rate == int(silence.findtext(f".//{dsp}SampleRate")) == 48000
    assert int(tone.findtext(f".//{dsp}BufferLength")) == speakers.BURST_MS * rate // 1000
    assert int(silence.findtext(f".//{dsp}BufferLength")) == (speakers.SLOT_MS - speakers.BURST_MS) * rate // 1000
    assert float(tone.findtext(f".//{dsp}Frequency")) == speakers.TONE_HZ
    assert (float(tone.findtext(f".//{dsp}Amplitude")), float(silence.findtext(f".//{dsp}Amplitude"))) == (1, 0)
    limits = yaml.safe_load((ROOT / "config" / "thresholds.yml").read_text(encoding="utf-8"))["speakerArray"]
    lo, hi = limits["bandHz"]
    assert lo < speakers.TONE_HZ < hi
    # A slot is never taken for the next, and the recording holds 31 speakers (a 32-channel card less its sync channel).
    assert limits["maxLatencyMs"] + speakers.BURST_MS < speakers.SLOT_MS
    assert speakers.needed_seconds(31) <= speakers.RECORD_SECONDS


def test_the_microphone_s_recording_of_the_speakers_is_written_beside_raw_file():
    # The judge reads <RawFile stem>-SpeakerArray.wav (judge.speaker_path): the microphone from Go, as long as the
    # judge's RECORD_SECONDS, with RawFile mapped down from the launch property.
    from coen_qc_preflight_rig import judge, speakers

    wf = lint.Workflow(ROOT, "dome.bonsai")
    group, nodes, edges = _group(wf, "SpeakerRecording")
    names = [n.findtext(W + "Name") for n in nodes]
    (writer,) = [i for i, n in enumerate(nodes) if _combinator(n) == "bau:AudioWriter"]
    assert {label for a, b, label in edges if b == writer} == {"Source1", "Source2", "Source3"}
    assert "Microphone-UltraMic.Data" in names and names.count("SpeakerArrayGo") == 2
    text = ET.tostring(group, encoding="unicode").replace("&quot;", '"')
    assert 'it.Remove(it.LastIndexOf(".")) + "-SpeakerArray.wav"' in text
    assert f"DueTime>PT{speakers.RECORD_SECONDS}S</" in text
    top, top_edges = _top(wf)
    at = [i for i, n in enumerate(top) if n.findtext(W + "Name") == "SpeakerRecording"]
    (raw,) = [i for i, n in enumerate(top) if [p.get("Name") for p in n.iter(W + "Property")] == ["RawFile"]]
    assert [(raw, at[0])] == [(a, b) for a, b, _ in top_edges if b in at]
    assert judge.speaker_path(Path("C:/c/preflight/raw.csv")).name == "raw-SpeakerArray.wav"


def _top(wf):
    return lint.nodes_and_edges(wf.root.find(W + "Workflow"))


def test_the_rig_list_is_in_a_hardware_group_as_in_every_task(wf):
    rig_list = KINDS[wf.file][0]
    nodes, _ = _top(wf)
    (hardware,) = [n for n in nodes if n.findtext(W + "Name") == "Hardware"]
    assert f'Path="{RIG_LIST_PATHS[rig_list]}"' in ET.tostring(hardware, encoding="unicode")
    assert not any(n.get("Path", "").endswith(f"{rig_list}.bonsai") for n in nodes)


def test_live_view_is_last_and_fed_by_nothing(wf):
    assert lint.live_view_problems(wf) == []


def test_the_launch_id_reaches_the_controller(wf):
    assert lint.launch_id_problems(wf) == []


def test_a_white_field_lies_under_the_sync_square():
    # The projector check was measured on a white field over ProjectorDisplay's whole view (azimuth -135 to 135,
    # elevation -22.5 to 82.5); without it GREEN-DOME-1's photodiode never saw the square go dark (13 Dec 2026). It is
    # asked about by no one. lib-coen-rigs' ProjectorDisplay draws the square on its own layer, above any task's, so the
    # preflight draws no square: the white field is its one quad.
    wf = lint.Workflow(ROOT, "dome.bonsai")
    assert "TestPattern" not in wf.text and "fill the screen" not in wf.text
    nodes, edges = _top(wf)
    names = [n.findtext(W + "Name") for n in nodes]
    field, timing = names.index("WhiteField"), names.index("ProjectorTiming")
    assert field < timing
    assert not [a for a, b, _ in edges if b == field]
    group = nodes[field]
    assert any(e.get(XSI) == "SubscribeSubject" and e.findtext(W + "Name") == "DrawStimuli" for e in group.iter(W + "Expression"))
    (quad,) = [e for e in group.iter(W + "Expression") if e.get("Path") == "BonVision:Primitives.DrawQuad.bonsai"]
    got = [float(quad.findtext(W + k)) for k in ("ExtentX", "ExtentY", "LocationX", "LocationY", "ColorR", "ColorG", "ColorB", "ColorA")]
    assert got == [135 - -135, 82.5 - -22.5, 0, (82.5 + -22.5) / 2, 1, 1, 1, 1]
    assert wf.text.count("BonVision:Primitives.DrawQuad.bonsai") == 1 and float(quad.findtext(W + "Layer")) < 450


def test_pulse_and_reset_are_the_board_piece_s(wf):
    # lib's ManualPulses declares and writes them (every pulse timed by the board; its tests are lib's
    # PulseCommandsTests), so neither preflight writes board registers by hand.
    nodes, _ = _top(wf)
    (hardware,) = [n for n in nodes if n.findtext(W + "Name") == "Hardware"]
    assert ET.tostring(hardware, encoding="unicode").count('Path="CoenRigs.Devices:ManualPulses.bonsai"') == 1

def test_the_dome_s_display_is_a_launch_property():
    # DisplayDevice from the launch, mapped down to DomeHardware, as in the dome tasks and the projector calibration.
    wf = lint.Workflow(ROOT, "dome.bonsai")
    nodes, edges = lint.nodes_and_edges(lint.child(wf.root, W + "Workflow"))
    (hardware,) = [i for i, n in enumerate(nodes) if n.findtext(W + "Name") == "Hardware"]
    (top,) = [a for a, b, _ in edges if b == hardware]
    assert [p.get("Name") for p in nodes[top].iter(W + "Property")] == ["DisplayDevice"]
    inner, inner_edges = lint.nodes_and_edges(nodes[hardware].find(W + "Workflow"))
    (dome,) = [i for i, n in enumerate(inner) if n.get("Path") == "CoenRigs.Blocks:DomeHardware.bonsai"]
    (mapping,) = [a for a, b, _ in inner_edges if b == dome]
    assert [p.get("Name") for p in inner[mapping].iter(W + "Property")] == ["DisplayDevice"]


ZAPIT_CAMERA_VIEW = "CoenRigs.Zapit:ZapitCameraView.bonsai"


def test_the_dome_opens_the_zapit_camera_with_lib_s_zapit_camera_view():
    # rig.yml's camera: zapit: entry is a camera the check lists (Camera-Zapit); lib's ZapitCameraView opens it alone and
    # taps it into DeviceTicks itself, so the preflight has no tap of its own. Top level, after PreflightChecks (whose
    # DeviceTicks it feeds), before LiveView (which finds only subjects built before it), fed by and feeding nothing.
    wf = lint.Workflow(ROOT, "dome.bonsai")
    assert wf.text.count(f'Path="{ZAPIT_CAMERA_VIEW}"') == 1
    assert not [e for e in wf.root.iter() if (e.get(XSI) or "").endswith(":PreflightTap")]
    nodes, edges = _top(wf)
    at = {n.get("Path") or n.findtext(W + "Name"): i for i, n in enumerate(nodes)}
    view = at[ZAPIT_CAMERA_VIEW]
    assert at[lint.PREFLIGHT_CHECKS] < view < at["LiveView"]
    assert not [e for e in edges if view in e[:2]]
    # The preflight neither opens the camera for a task nor reads or declares any of its subjects.
    assert "ConnectForTaskZapitDaq" not in wf.text
    assert not [n for n in wf.root.iter(W + "Expression") if (n.findtext(W + "Name") or "").startswith(("Camera-Zapit", "Zapit"))]


def test_the_box_has_no_zapit_camera():
    assert ZAPIT_CAMERA_VIEW not in lint.Workflow(ROOT, "bbox.bonsai").text


def test_the_microphone_s_first_2_s_from_go_are_written_beside_raw_file():
    # The judge reads <RawFile stem>-Microphone-UltraMic.wav (judge.burst_path); lib-coen-rigs PR #36's names.
    wf = lint.Workflow(ROOT, "dome.bonsai")
    group = next(e for e in wf.root.iter(W + "Expression") if e.findtext(W + "Name") == "MicrophoneBurst")
    nodes, edges = lint.nodes_and_edges(group.find(W + "Workflow"))
    names = [n.findtext(W + "Name") for n in nodes]
    (writer,) = [i for i, n in enumerate(nodes) if n.find(W + "Combinator") is not None and n.find(W + "Combinator").get(XSI) == "bau:AudioWriter"]
    assert nodes[writer].findtext(".//{clr-namespace:Bonsai.Audio;assembly=Bonsai.Audio}Overwrite") == "true"
    feeds = {label: a for a, b, label in edges if b == writer}
    assert set(feeds) == {"Source1", "Source2", "Source3"}
    assert "Microphone-UltraMic.Data" in names and names.count("ExperimentGo") == 2
    assert 'it.Remove(it.LastIndexOf(".")) + "-Microphone-UltraMic.wav"' in ET.tostring(group, encoding="unicode").replace("&quot;", '"')
    from coen_qc_preflight_rig import judge, microphone

    assert f"<rx:DueTime>PT{microphone.BURST_SECONDS}S</rx:DueTime>" in wf.text

    assert judge.burst_path(Path("C:/c/preflight/raw.csv"), "Microphone-UltraMic").name == "raw-Microphone-UltraMic.wav"


SCR = "{clr-namespace:Bonsai.Scripting.Expressions;assembly=Bonsai.Scripting.Expressions}"
P1 = "{clr-namespace:;assembly=Extensions}"


def _combinator(node):
    c = node.find(W + "Combinator")
    return c.get(XSI) if c is not None else None


def test_the_projector_s_timing_is_written_beside_raw_file():
    # Pip, 13 Dec 2026: lib-coen-rigs' sync square (ProjectorDisplay draws it; SyncSquare true white) white or black on
    # each frame from Go in a known pattern: in each DrawStimuli tick ProjectorCode gives the bit and it goes straight
    # into SyncSquare, drawn on that frame. ProjectorCode never completes (a multicast passes completion to its subject).
    # The lib's frame rows (ProjectorFrames, Harp-stamped by the lib) from the pattern's first frame, with the board's
    # DigitalInputState, go into <RawFile stem>-ProjectorTiming.csv, the file the judge reads back (projector_timing):
    # the preflight has no experiment folder, so the lib's Projector-Display_Frames log is never written.
    from coen_qc_preflight_rig import projector_timing

    wf = lint.Workflow(ROOT, "dome.bonsai")
    assert not [e for e in wf.root.iter() if (e.get(XSI) or "").endswith(":HarpNow")]  # the lib stamps the frames
    group = next(e for e in wf.root.iter(W + "Expression") if e.findtext(W + "Name") == "ProjectorTiming")
    nodes, edges = lint.nodes_and_edges(group.find(W + "Workflow"))
    names = [n.findtext(W + "Name") for n in nodes]
    (code,) = [i for i, n in enumerate(nodes) if _combinator(n) == "p1:ProjectorCode"]
    assert {names[a]: label for a, b, label in edges if b == code} == {"DrawStimuli": "Source1", "ProjectorGo": "Source2"}
    got = {c.tag.split("}")[1]: int(c.text) for c in nodes[code].find(W + "Combinator")}
    assert got == {"LeadFrames": 120, "CodeFrames": 511, "TailFrames": 120}
    (send,) = [b for a, b, _ in edges if a == code]
    assert (nodes[send].get(XSI), names[send]) == ("MulticastSubject", "SyncSquare")
    assert not [e for e in wf.root.iter(W + "Expression") if (e.get(XSI) or "").startswith("rx:") and (e.get(XSI) or "").endswith("Subject")
                and e.findtext("{clr-namespace:Bonsai.Reactive;assembly=Bonsai.Core}Name") == "SyncSquare"]
    cs = (ROOT / "src" / "Extensions" / "Preflight.cs").read_text(encoding="utf-8")
    assert ".Concat(Observable.Never<bool>())" in cs and "class HarpNow" not in cs
    (writer,) = [i for i, n in enumerate(nodes) if _combinator(n) == "p1:WriteProjectorTiming"]
    feeds = {label: a for a, b, label in edges if b == writer}
    assert set(feeds) == {"Source1", "Source2", "Source3"}
    assert names[feeds["Source2"]] == f"{projector_timing.BOARD}.Data"
    row = feeds["Source1"]  # the lib's rows as (harpTime, frameNumber, syncSquareWhite)
    assert nodes[row].findtext(W + "Selector") == "Seconds,Value.FrameNumber,Value.SyncSquareWhite"
    (skip,) = [a for a, b, _ in edges if b == row]
    assert _combinator(nodes[skip]) == "rx:SkipUntil"
    assert {(names[a] or a, label) for a, b, label in edges if b == skip} == {("ProjectorFrames", "Source1"), ("ProjectorGo", "Source2")}
    # SkipUntil drops its trigger after the first value: on the multicast it would send one bit. The multicast feeds nothing.
    assert not [b for a, b, _ in edges if a == send]
    assert names.count("ProjectorGo") == 2
    text = ET.tostring(group, encoding="unicode").replace("&quot;", '"')
    assert 'it.Remove(it.LastIndexOf(".")) + "-ProjectorTiming.csv"' in text
    assert projector_timing.recording_path(Path("C:/c/preflight/raw.csv")).name == "raw-ProjectorTiming.csv"
    # The rows hold the whole pattern at 240 Hz and its light after, and the test stays seconds, never minutes.
    seconds = float(nodes[writer].find(W + "Combinator").findtext(P1 + "RecordSeconds"))
    assert sum(got.values()) / 240 + 0.2 < seconds <= 10
    top, top_edges = _top(wf)
    at = {n.findtext(W + "Name") or n.get("Path"): i for i, n in enumerate(top)}
    assert [top[a].find(W + "Property").get("Name") for a, b, _ in top_edges if b == at["ProjectorTiming"]] == ["RawFile"]


@pytest.mark.parametrize("name", KINDS)
def test_devices_is_a_launch_property_into_the_check(name):
    # A retest (app-rig-control, 14 Dec 2026): the names reach PreflightChecks, which counts only those.
    text = (ROOT / "src" / name).read_text(encoding="utf-8-sig")
    assert "Devices" in re.findall(r'<Property Name="(\w+)"', text.split("CoenRigs.Devices:PreflightChecks.bonsai")[0])


def test_each_stimulus_runs_only_when_its_device_is_checked():
    text = (ROOT / "src" / "dome.bonsai").read_text(encoding="utf-8-sig")
    group = text[text.index("<Name>CheckedDevices</Name>"):text.index("<Name>SpeakerTest</Name>")]
    assert re.findall(r"<dev:Device>(\w+)</dev:Device>", group) == ["SpeakerArray", "Projector"]
    assert re.findall(r'"rx:AsyncSubject">\s*<Name>(\w+)</Name>', group) == ["SpeakerArrayGo", "ProjectorGo"]
    white = text[text.index("<Name>WhiteField</Name>"):text.index("<Name>MicrophoneBurst</Name>")]
    assert "<dev:Device>Projector</dev:Device>" in white
