"""Each rig kind's preflight against the lab's rules for a workflow's hardware (open_rigs.rigs.workflow_lint): the domes'
(src\\dome.bonsai, DomeHardware) and the behaviour boxes' (src\\bbox.bonsai, BBoxHardware), each its rig list, the lab's
check (OpenRigs.Devices PreflightChecks) and its task file, never a device opened by hand (Pip, 16 Nov 2026)."""

import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
import yaml
from open_rigs.rigs import workflow_lint as lint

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
    "DomeHardware": "OpenRigs.Devices:DomeHardware.bonsai",
    "DomeHardwareTaps": "OpenRigs.Devices:DomeHardwareTaps.bonsai",
    "BBoxHardware": "OpenRigs.Devices:BBoxHardware.bonsai",
    "BBoxHardwareTaps": "OpenRigs.Devices:BBoxHardwareTaps.bonsai",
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
    assert 'Path="OpenRigs.Audio:SpeakerMixer.bonsai"' not in wf.text  # the rig list's mixer, never a second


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
    thresholds = yaml.safe_load((ROOT / "config" / "thresholds.yml").read_text(encoding="utf-8"))
    # A kind a person is asked about is a kind the judge holds to the person's answer, and only on the domes.
    assert set(doc["questions"]) == ({k for k, v in thresholds.items() if v.get("personConfirms")} if wf.file == "dome.bonsai" else set())


def test_a_stop_ends_headless_bonsai_even_when_its_teardown_is_held_up(wf):
    # GREEN-DOME-2, 15 Nov 2026: End Testing's stop at the speaker question left Bonsai running until the agent's kill
    # 30 s later. OpenRigs.Control's EndAfterStop ends it 2 s after the stop, a source of its own.
    assert wf.text.count("orcl:EndAfterStop") == 1 and "<orcl:GraceSeconds>2</orcl:GraceSeconds>" in wf.text


def test_each_speaker_s_test_sound_is_counted_into_the_check():
    # Pip, 15 Nov 2026: evidence the speakers played. Each sound past the rig list's SpeakerMixer (MixerStimulusSounds)
    # is counted per rig.yml speaker into PreflightChecks' SpeakerSounds; each speaker's sound at the lab's default level.
    wf = lint.Workflow(ROOT, "dome.bonsai")
    group = next(e for e in wf.root.iter(W + "Expression") if e.findtext(W + "Name") == "SpeakerTest")
    nodes, edges = lint.nodes_and_edges(group.find(W + "Workflow"))
    (count,) = [i for i, n in enumerate(nodes) if n.find(W + "Combinator") is not None and n.find(W + "Combinator").get(XSI) == "p1:CountSpeakerSounds"]
    fed = {label: nodes[a].findtext(W + "Name") for a, b, label in edges if b == count}
    assert fed == {"Source1": "MixerStimulusSounds", "Source2": "RigConfigs"}
    assert [nodes[b].findtext(W + "Name") for a, b, _ in edges if a == count] == ["SpeakerSounds"]
    text = ET.tostring(group, encoding="unicode")
    # -30 dBFS RMS is measured outside the silent half (lib SoundLevel rule, Nov 2026): the tone plays 3.01 dB
    # quieter than under the old whole-buffer RMS (Pip accepted), so the workflow value stays -30.
    assert text.count(":SpeakerBuffer") == 1 and "LevelDbfs>-30<" in text
    assert 'Prompt.StartsWith("SpeakerArray:")' in text and "Name>Confirms</" in text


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


def test_the_test_pattern_fills_the_projector_view():
    # ProjectorDisplay's view is azimuth -135 to 135 and elevation -22.5 to 82.5 degrees; the question asks whether the
    # pattern fills the screen, so it is that whole view (it was 120 by 60).
    wf = lint.Workflow(ROOT, "dome.bonsai")
    (quad,) = [e for e in wf.root.iter(W + "Expression") if e.get("Path") == "BonVision:Primitives.DrawQuad.bonsai"]
    got = [float(quad.findtext(W + k)) for k in ("ExtentX", "ExtentY", "LocationX", "LocationY")]
    assert got == [135 - -135, 82.5 - -22.5, 0, (82.5 + -22.5) / 2]


def test_pulse_and_reset_are_the_board_piece_s(wf):
    # lib's ManualPulses declares and writes them (every pulse timed by the board; its tests are lib's
    # PulseCommandsTests), so neither preflight writes board registers by hand.
    nodes, _ = _top(wf)
    (hardware,) = [n for n in nodes if n.findtext(W + "Name") == "Hardware"]
    assert ET.tostring(hardware, encoding="unicode").count('Path="OpenRigs.Devices:ManualPulses.bonsai"') == 1

def test_the_dome_s_display_is_a_launch_property():
    # DisplayDevice from the launch, mapped down to DomeHardware, as in the dome tasks and the projector calibration.
    wf = lint.Workflow(ROOT, "dome.bonsai")
    nodes, edges = lint.nodes_and_edges(lint.child(wf.root, W + "Workflow"))
    (hardware,) = [i for i, n in enumerate(nodes) if n.findtext(W + "Name") == "Hardware"]
    (top,) = [a for a, b, _ in edges if b == hardware]
    assert [p.get("Name") for p in nodes[top].iter(W + "Property")] == ["DisplayDevice"]
    inner, inner_edges = lint.nodes_and_edges(nodes[hardware].find(W + "Workflow"))
    (dome,) = [i for i, n in enumerate(inner) if n.get("Path") == "OpenRigs.Devices:DomeHardware.bonsai"]
    (mapping,) = [a for a, b, _ in inner_edges if b == dome]
    assert [p.get("Name") for p in inner[mapping].iter(W + "Property")] == ["DisplayDevice"]


ZAPIT_CAMERA_VIEW = "OpenRigs.Opto.ZapitBonsai:ZapitCameraView.bonsai"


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
    # The judge reads <RawFile stem>-Microphone-UltraMic.wav (judge.burst_path); lib-open-rigs PR #36's names.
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
