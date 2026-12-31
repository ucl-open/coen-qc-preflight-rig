"""Each rig kind's preflight against the lab's rules for a workflow's hardware (coen_rigs.rigs.workflow_lint): the domes'
(src\\dome.bonsai, DomeHardware), the behaviour boxes' (src\\bbox.bonsai, BBoxHardware) and the open LED arena's
(src\\arena.bonsai, ArenaHardware), each its rig list, the lab's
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
ARENA = ["TimestampGeneratorGen3-Main", "BehaviorBoard-Main", "LicketySplit-Left", "LicketySplit-Right", "Camera-Overhead", "LedArena-Main"]
# Each workflow: its rig list, the devices it drives, its task file.
KINDS = {
    "dome.bonsai": ("DomeHardware", DOME, "task-dome.yml"),
    "bbox.bonsai": ("BBoxHardware", ["BehaviorBoard-Main", "Camera-Overhead"], "task-bbox.yml"),
    "arena.bonsai": ("ArenaHardware", ARENA, "task-arena.yml"),
}
# The rig lists and their taps as include paths, written whole so the move to lib-coen-rigs moves them by its table.
RIG_LIST_PATHS = {
    "DomeHardware": "CoenRigs.Blocks:DomeHardware.bonsai",
    "DomeHardwareTaps": "CoenRigs.Blocks:DomeHardwareTaps.bonsai",
    "BBoxHardware": "CoenRigs.Blocks:BBoxHardware.bonsai",
    "BBoxHardwareTaps": "CoenRigs.Blocks:BBoxHardwareTaps.bonsai",
    "ArenaHardware": "CoenRigs.Blocks:ArenaHardware.bonsai",
    "ArenaHardwareTaps": "CoenRigs.Blocks:ArenaHardwareTaps.bonsai",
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
    # The rig list's taps include (DomeHardwareTaps, BBoxHardwareTaps, ArenaHardwareTaps) taps each piece's data, and the dome's
    # projector frames, into DeviceTicks.
    assert lint.preflight_tap_problems(wf) == []
    assert f'Path="{RIG_LIST_PATHS[KINDS[wf.file][0] + "Taps"]}"' in wf.text


def test_the_check_is_the_lab_s_with_no_experiment_folder(wf):
    assert wf.text.count(f'Path="{lint.PREFLIGHT_CHECKS}"') == 1
    assert lint.no_experiment_folder_problems(wf) == []
    assert lint.undeclared_commands(wf) == [] and lint.declared_twice(wf) == []
    assert ("PreflightChecks", "command", "Check") in lint.control_declarations(wf)


def test_its_task_file_is_the_rig_kind_s(wf):
    _, _, task = KINDS[wf.file]
    (checks,) = [e for e in wf.root.iter(W + "Expression") if e.get("Path") == lint.PREFLIGHT_CHECKS]
    assert checks.findtext(W + "TaskPath") == f"..\\config\\{task}"
    doc = yaml.safe_load((ROOT / "config" / task).read_text(encoding="utf-8"))
    # Nothing is asked of the person (Pip, 13 Dec 2026): the microphone hears the speakers, the photodiode sees the
    # projector's square; the lib's task file has no questions (lib-coen-rigs 2.0.0 refuses the key).
    assert set(doc) == {"countSeconds"} and 1 <= doc["countSeconds"] <= 60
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


def _inner(node):
    """A SelectMany's nested workflow: its nodes and edges."""
    return lint.nodes_and_edges(node.find(W + "Workflow"))


def _part(wf, group_name, select_many):
    """A part's group and its SelectMany's inner nodes and edges, checking the part's shape: CheckStarted, ChecksOfKind
    its kind, the SelectMany, then CheckPartDone; inside, the check from WorkflowInput into an AsyncSubject, a writer's
    output into PartDone of the same kind with that check. Gives (kind, inner nodes, inner edges)."""
    _, nodes, edges = _group(wf, group_name)
    names = [n.findtext(W + "Name") for n in nodes]
    (many,) = [i for i, n in enumerate(nodes) if n.get(XSI) == "rx:SelectMany" and n.findtext(W + "Name") == select_many]
    (kind_node,) = [a for a, b, _ in edges if b == many]
    assert _combinator(nodes[kind_node]) == "dev:ChecksOfKind"
    kind = nodes[kind_node].findtext(".//{clr-namespace:CoenRigs.Devices;assembly=CoenRigs.Devices}Kind")
    assert [names[a] for a, b, _ in edges if b == kind_node] == ["CheckStarted"]
    assert [(nodes[b].get(XSI), names[b]) for a, b, _ in edges if a == many] == [("MulticastSubject", "CheckPartDone")]
    inner, inner_edges = _inner(nodes[many])
    inner_names = [n.findtext(W + "Name") for n in inner]
    (done,) = [i for i, n in enumerate(inner) if _combinator(n) == "dev:PartDone"]
    assert inner[done].findtext(".//{clr-namespace:CoenRigs.Devices;assembly=CoenRigs.Devices}Kind") == kind
    check = inner_names[1]
    assert inner[0].get(XSI) == "WorkflowInput" and inner[1].get(XSI) == "rx:AsyncSubject" and (0, 1, "Source1") in inner_edges
    assert {label: inner_names[a] for a, b, label in inner_edges if b == done}["Source2"] == check
    return kind, inner, inner_edges


def test_each_check_of_the_speakers_sends_every_burst_once():
    # Pip, 13 Dec 2026: the microphone decides, no person asked. At each check of SpeakerArray (CheckStarted, ChecksOfKind
    # speakerArray) every speaker's sound goes to the mixer once, the sounds made once at Start (TestSounds); each at
    # the lab's default level. The sends never complete, so StimulusSounds never does.
    wf = lint.Workflow(ROOT, "dome.bonsai")
    group, nodes, edges = _group(wf, "SpeakerTest")
    names = [n.findtext(W + "Name") for n in nodes]
    text = ET.tostring(group, encoding="unicode")
    # -30 dBFS RMS is measured outside the silent part (lib SoundLevel rule, Nov 2026), so the workflow value stays -30.
    assert text.count(":SpeakerBuffer") == 1 and "LevelDbfs>-30<" in text
    assert "CountSpeakerSounds" not in wf.text and "SpeakerSounds" not in wf.text and "Confirm" not in wf.text
    sends = [i for i, n in enumerate(nodes) if n.get(XSI) == "MulticastSubject" and names[i] == "StimulusSounds"]
    (merge,) = [a for a, b, _ in edges if b in sends and _combinator(nodes[a]) == "rx:Merge"]
    (bursts,) = [a for a, b, _ in edges if b == merge]
    assert names[bursts] == "Bursts" and nodes[bursts].get(XSI) == "rx:SelectMany"
    (kind,) = [a for a, b, _ in edges if b == bursts]
    assert _combinator(nodes[kind]) == "dev:ChecksOfKind"
    assert nodes[kind].findtext(".//{clr-namespace:CoenRigs.Devices;assembly=CoenRigs.Devices}Kind") == "speakerArray"
    assert [names[a] for a, b, _ in edges if b == kind] == ["CheckStarted"]
    inner, inner_edges = _inner(nodes[bursts])
    inner_names = [n.findtext(W + "Name") for n in inner]
    (take,) = [i for i, n in enumerate(inner) if _combinator(n) == "rx:Take"]
    assert [inner_names[a] for a, b, _ in inner_edges if b == take] == ["TestSounds"]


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
    # A slot is never taken for the next; the recording holds every slot however late, and the latency allowed.
    assert limits["maxLatencyMs"] + speakers.BURST_MS < speakers.SLOT_MS
    assert limits["maxLatencyMs"] == speakers.LATENCY_ALLOWED_MS
    group, _, _ = _group(lint.Workflow(ROOT, "dome.bonsai"), "SpeakerTest")
    text = ET.tostring(group, encoding="unicode")
    slot, latency = speakers.SLOT_MS / 1000, speakers.LATENCY_ALLOWED_MS / 1000
    assert f"TimeSpan.FromSeconds((it.Speakers.Count + 1) * {slot:g} + {latency:g})" in text
    assert speakers.record_seconds(31) == (31 + 1) * slot + latency


def test_the_microphone_s_recording_of_the_speakers_is_the_check_s_speakerarray_wav():
    # The judge reads the check's SpeakerArray.wav (judge.speaker_path): the microphone from the check's start for
    # SpeakerRecordingTime (TakeFor), at rig.yml's rate, then the part's end once the writer has closed it.
    from coen_qc_preflight_rig import judge

    wf = lint.Workflow(ROOT, "dome.bonsai")
    kind, inner, inner_edges = _part(wf, "SpeakerRecording", "Recording")
    assert kind == "speakerArray"
    names = [n.findtext(W + "Name") for n in inner]
    (writer,) = [i for i, n in enumerate(inner) if _combinator(n) == "bau:AudioWriter"]
    feeds = {label: a for a, b, label in inner_edges if b == writer}
    assert set(feeds) == {"Source1", "Source2", "Source3"}
    assert _combinator(inner[feeds["Source1"]]) == "p1:TakeFor"
    assert {label: names[a] for a, b, label in inner_edges if b == feeds["Source1"]} == \
        {"Source1": "Microphone-UltraMic.Data", "Source2": "SpeakerRecordingTime"}
    text = ET.tostring(inner[feeds["Source2"]], encoding="unicode") + "".join(ET.tostring(n, encoding="unicode") for n in inner)
    assert 'it.Folder + "SpeakerArray.wav"' in text.replace("&quot;", '"')
    assert judge.speaker_path(Path("C:/c/preflight/checks/20261214-193005")).name == "SpeakerArray.wav"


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
    # On from Start (as the photodiode check was measured) and at every check, whatever its devices: no ChecksOfKind.
    # The WhiteField command turns it off or on by hand (test_the_dome_s_by_hand_commands).
    assert "ChecksOfKind" not in ET.tostring(group, encoding="unicode")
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
    # The preflight neither opens the camera for a task nor declares any of its subjects, and reads its frames alone, after
    # it, for the masking light; ZapitTriggerLine is the Behavior board's line, not the camera's or the Zapit card's.
    assert "ConnectForTaskZapitDaq" not in wf.text
    zapit = [n.findtext(W + "Name") for n in wf.root.iter(W + "Expression") if (n.findtext(W + "Name") or "").startswith(("Camera-Zapit", "Zapit"))]
    assert zapit == ["ZapitTriggerLine", "Camera-Zapit.Data", "ZapitTriggerLine"]
    assert view < at["MaskingLightTest"] < at["LiveView"]


@pytest.mark.parametrize("name", ["bbox.bonsai", "arena.bonsai"])
def test_the_box_and_the_arena_have_no_zapit_camera(name):
    assert ZAPIT_CAMERA_VIEW not in lint.Workflow(ROOT, name).text


def test_the_microphone_s_first_2_s_are_the_check_s_microphone_wav():
    # The judge reads the check's Microphone-UltraMic.wav (judge.burst_path); lib-coen-rigs PR #36's names. The rate is
    # read once at Start, as Microphone-UltraMic never completes.
    from coen_qc_preflight_rig import judge, microphone

    wf = lint.Workflow(ROOT, "dome.bonsai")
    kind, inner, inner_edges = _part(wf, "MicrophoneBurst", "Burst")
    assert kind == "microphone"
    names = [n.findtext(W + "Name") for n in inner]
    (writer,) = [i for i, n in enumerate(inner) if _combinator(n) == "bau:AudioWriter"]
    assert inner[writer].findtext(".//{clr-namespace:Bonsai.Audio;assembly=Bonsai.Audio}Overwrite") == "true"
    feeds = {label: a for a, b, label in inner_edges if b == writer}
    assert set(feeds) == {"Source1", "Source2", "Source3"}
    (until,) = [feeds["Source1"]]
    assert _combinator(inner[until]) == "rx:TakeUntil"
    assert {label: names[a] for a, b, label in inner_edges if b == until}["Source1"] == "Microphone-UltraMic.Data"
    text = "".join(ET.tostring(n, encoding="unicode") for n in inner).replace("&quot;", '"')
    assert 'it.Folder + "Microphone-UltraMic.wav"' in text
    (timer,) = [a for a, b, label in inner_edges if b == until and label == "Source2"]
    assert _combinator(inner[timer]) == "rx:Timer"
    assert inner[timer].findtext(".//{clr-namespace:Bonsai.Reactive;assembly=Bonsai.Core}DueTime") == f"PT{microphone.BURST_SECONDS}S"
    _, nodes, edges = _group(wf, "MicrophoneBurst")
    outer = [n.findtext(W + "Name") for n in nodes]
    assert "MicrophoneSampleRate" in outer and "Microphone-UltraMic" in outer
    assert judge.burst_path(Path("C:/c/preflight/checks/20261214-193005"), "Microphone-UltraMic").name == "Microphone-UltraMic.wav"


SCR = "{clr-namespace:Bonsai.Scripting.Expressions;assembly=Bonsai.Scripting.Expressions}"
P1 = "{clr-namespace:;assembly=Extensions}"


def _combinator(node):
    c = node.find(W + "Combinator")
    return c.get(XSI) if c is not None else None


def test_the_projector_s_timing_is_the_check_s_projectortiming_csv():
    # Pip, 13 Dec 2026: lib-coen-rigs' sync square (ProjectorDisplay draws it; SyncSquare true white) white or black on
    # each frame from each check of Projector in a known pattern: in each DrawStimuli tick ProjectorCode gives the bit
    # and it goes straight into SyncSquare, drawn on that frame; a new check starts the pattern again (Switch).
    # ProjectorCode never completes (a multicast passes completion to its subject). The lib's frame rows
    # (ProjectorFrames, Harp-stamped by the lib) from the check's start, with the board's DigitalInputState, go into the
    # check's ProjectorTiming.csv, the file the judge reads back (projector_timing).
    from coen_qc_preflight_rig import projector_timing

    wf = lint.Workflow(ROOT, "dome.bonsai")
    assert not [e for e in wf.root.iter() if (e.get(XSI) or "").endswith(":HarpNow")]  # the lib stamps the frames
    _, nodes, edges = _group(wf, "ProjectorTiming")
    names = [n.findtext(W + "Name") for n in nodes]
    (code,) = [i for i, n in enumerate(nodes) if _combinator(n) == "p1:ProjectorCode"]
    feeds = {label: a for a, b, label in edges if b == code}
    assert names[feeds["Source1"]] == "DrawStimuli" and _combinator(nodes[feeds["Source2"]]) == "dev:ChecksOfKind"
    assert nodes[feeds["Source2"]].findtext(".//{clr-namespace:CoenRigs.Devices;assembly=CoenRigs.Devices}Kind") == "projector"
    got = {c.tag.split("}")[1]: int(c.text) for c in nodes[code].find(W + "Combinator")}
    assert got == {"LeadFrames": 120, "CodeFrames": 511, "TailFrames": 120}
    (send,) = [b for a, b, _ in edges if a == code]
    assert (nodes[send].get(XSI), names[send]) == ("MulticastSubject", "SyncSquare")
    assert not [b for a, b, _ in edges if a == send]
    assert not [e for e in wf.root.iter(W + "Expression") if (e.get(XSI) or "").startswith("rx:") and (e.get(XSI) or "").endswith("Subject")
                and e.findtext("{clr-namespace:Bonsai.Reactive;assembly=Bonsai.Core}Name") == "SyncSquare"]
    cs = (ROOT / "src" / "TaskLogic" / "Preflight.cs").read_text(encoding="utf-8")
    assert ".Switch().Concat(Observable.Never<bool>())" in cs and "class HarpNow" not in cs
    kind, inner, inner_edges = _part(wf, "ProjectorTiming", "Timing")
    assert kind == "projector"
    inner_names = [n.findtext(W + "Name") for n in inner]
    (writer,) = [i for i, n in enumerate(inner) if _combinator(n) == "p1:WriteProjectorTiming"]
    wfeeds = {label: a for a, b, label in inner_edges if b == writer}
    assert set(wfeeds) == {"Source1", "Source2", "Source3"}
    assert inner_names[wfeeds["Source2"]] == f"{projector_timing.BOARD}.Data"
    row = wfeeds["Source1"]  # the lib's rows as (harpTime, frameNumber, syncSquareWhite)
    assert inner[row].findtext(W + "Selector") == "Seconds,Value.FrameNumber,Value.SyncSquareWhite"
    assert [inner_names[a] for a, b, _ in inner_edges if b == row] == ["ProjectorFrames"]
    text = "".join(ET.tostring(n, encoding="unicode") for n in inner).replace("&quot;", '"')
    assert 'it.Folder + "ProjectorTiming.csv"' in text
    assert projector_timing.recording_path(Path("C:/c/preflight/checks/20261214-193005")).name == "ProjectorTiming.csv"
    # The rows hold the whole pattern at 240 Hz and its light after, and the test stays seconds, never minutes.
    seconds = float(inner[writer].find(W + "Combinator").findtext(P1 + "RecordSeconds"))
    assert sum(got.values()) / 240 + 0.2 < seconds <= 10

PART_KINDS = {"dome.bonsai": "licketySplit,camera,microphone,speakerArray,projector", "bbox.bonsai": "",
              "arena.bonsai": "licketySplit,ledArena"}


@pytest.mark.parametrize("name", ["dome.bonsai", "arena.bonsai"])
def test_each_check_of_the_lick_detectors_writes_the_spouts_touches_for_the_water_bridge_check(name):
    # 23 Dec 2026 (BLUE-OPTO-2's bridge): at each check of a lick detector, both detectors' messages from the check's
    # start go into WriteLickTouches, which waits for each spout's touches (28 Dec 2026), as many as the judge needs, and
    # writes the check's LickTouches.csv, the file spout_touch judges, whole at its end; its end is PartDone's. Its
    # counts on the way are the touches metric. Both two-spout rig lists name the detectors so.
    from coen_qc_preflight_rig import spout_touch

    wf = lint.Workflow(ROOT, name)
    kind, inner, inner_edges = _part(wf, "SpoutTouches", "Touches")
    assert kind == "licketySplit"
    names = [n.findtext(W + "Name") for n in inner]
    (writer,) = [i for i, n in enumerate(inner) if _combinator(n) == "p1:WriteLickTouches"]
    feeds = {label: a for a, b, label in inner_edges if b == writer}
    assert (names[feeds["Source1"]], names[feeds["Source2"]]) == ("LicketySplit-Left.Data", "LicketySplit-Right.Data")
    settings = {c.tag.split("}")[1]: c.text for c in inner[writer].find(W + "Combinator")}
    assert (settings["LeftName"], settings["RightName"]) == ("LicketySplit-Left", "LicketySplit-Right")
    limits = yaml.safe_load((ROOT / "config" / "thresholds.yml").read_text(encoding="utf-8"))["spoutTouch"]
    assert int(settings["MinTouches"]) == limits["minTouches"], "the wait ends at what the judge needs"
    assert float(settings["MinTouchGapMs"]) == limits["minTouchGapMs"], "a touch is counted as the judge counts it"
    assert float(settings["MaxSeconds"]) == 55, "the longest wait, its file still written inside the check's 60 s part deadline"
    (path,) = [a for a, b, label in inner_edges if b == feeds["Source3"]]
    assert inner[path].get(XSI) == "Format" and inner[path].findtext(W + "Format") == "{0}" + spout_touch.FILE
    assert inner[path].findtext(W + "Selector") == "Folder" and names[[a for a, b, _ in inner_edges if b == path][0]] == names[1]
    (done,) = [i for i, n in enumerate(inner) if _combinator(n) == "dev:PartDone"]
    (metric,) = [i for i, n in enumerate(inner) if _combinator(n) == "orcl:ReportMetric"]
    assert inner[metric].find(W + "Combinator")[0].text == "touches"  # app-rig-control's preflight.TOUCH_METRIC
    assert [a for a, b, _ in inner_edges if b == metric] == [writer]
    assert {label: a for a, b, label in inner_edges if b == done}["Source1"] == metric, "done once the file is written"
    cs = (ROOT / "src" / "TaskLogic" / "Preflight.cs").read_text(encoding="utf-8")
    assert f'public const string Header = "{",".join(spout_touch.COLUMNS)}";' in cs
    top = [e.findtext(W + "Name") or e.get("Path") or e.get(XSI) for e in wf.root.find(W + "Workflow").find(W + "Nodes")]
    assert top[-2:] == ["SpoutTouches", "LiveView"]


def test_the_led_arena_s_tiles_are_the_check_s_led_arena_main_csv():
    # 16 Dec 2026: at each check of LedArena-Main, CheckTiles lights each rig.yml tile white in turn through the piece's
    # Commands (LedFrame.FromTiles against LedArena-Main's entry) and measures the overhead camera's frames, writing the
    # check's LedArena-Main.csv, the file coen_qc_preflight_rig.led_arena judges; its end, the file closed, is PartDone's.
    from coen_qc_preflight_rig import led_arena

    wf = lint.Workflow(ROOT, "arena.bonsai")
    kind, inner, inner_edges = _part(wf, "LedArenaTiles", "Tiles")
    assert kind == "ledArena"
    names = [n.findtext(W + "Name") for n in inner]
    (tiles,) = [i for i, n in enumerate(inner) if _combinator(n) == "p1:CheckTiles"]
    feeds = {label: names[a] for a, b, label in inner_edges if b == tiles}
    # Source4: the lines the arena's Arduino sends, whose Bitmask shown line starts each state's settleFrames (18 Dec 2026).
    assert feeds == {"Source1": "Camera-Overhead.Data", "Source2": "LedArena-Main", "Source3": names[1],
                     "Source4": "LedArena-Main.Data"}
    (send,) = [b for a, b, _ in inner_edges if a == tiles]
    assert (inner[send].get(XSI), names[send]) == ("MulticastSubject", "LedArena-Main.Commands")
    (done,) = [i for i, n in enumerate(inner) if _combinator(n) == "dev:PartDone"]
    assert {label: a for a, b, label in inner_edges if b == done}["Source1"] == send, "done once the part, its file closed, ends"
    settings = {c.tag.split("}")[1]: c.text for c in inner[tiles].find(W + "Combinator")}
    fixture = yaml.safe_load((ROOT / "tests" / "fixtures" / "PINK-ACUTE.yml").read_text(encoding="utf-8"))
    arena = fixture["ledArena"]["main"]
    assert settings["Camera"] == arena["camera"] == "Camera-Overhead"  # ArenaHardware's one camera
    # The search (the task's: rig.yml's brightness, then each of TileCheck.Ladder above it) at its worst, every brightness
    # tried through to its last tile (1 + 2 x tiles states a brightness), then the pass (2 x tiles + 1 states): 352 states
    # for PINK-ACUTE's 25 tiles from brightness 10 (6 brightnesses). Each state waits for the arena to say it showed it,
    # then settleFrames frames from the first frame after: at most SHOWN_S + settleFrames / rate. SHOWN_S is the arena's
    # answer: its bitmask packet (5.0 ms at 115200 baud), FastLED.show (about 12 ms at 400 LEDs), the answer back, and at a
    # new brightness its packet's round trip first (lib-coen-rigs led-arena.md: the light changes about 20 ms after the
    # frame is written). With the first frame and the 1 s close it ends inside the part's own limit, which ends inside the
    # check's 60 s part deadline: at the fixture's 50 frames/s and settleFrames 5, and at the rig's 150 with the 15
    # PINK-ACUTE's rig.yml now has (18 Dec 2026), each 352 x (0.03 + 0.1) s, 45.8 s.
    shown_s = 0.03
    cs = (ROOT / "src" / "TaskLogic" / "Preflight.cs").read_text(encoding="utf-8")
    ladder = [int(b) for b in re.search(r"int\[\] Ladder = \{ ([\d, ]+) \};", cs).group(1).split(",")]
    assert ladder == [1, 2, 4, 8, 16, 32, 64, 128, 255]  # the task's TileMapping.Ladder (coen-arena-localization TileMapper.cs)
    tried = 1 + len([b for b in ladder if b > arena["brightness"]])
    states = 1 + 2 * len(arena["tiles"]) * tried + 2 * len(arena["tiles"]) + 1
    assert (tried, states) == (6, 352)
    rate = fixture["behaviorBoard"]["main"]["cameraTriggerController"]["trigger0Frequency"]
    assert (rate, arena["tileMapping"]["settleFrames"]) == (50, 5)
    for frames_s, settle in ((rate, arena["tileMapping"]["settleFrames"]), (150, 15)):
        seconds = 1 / frames_s + states * (shown_s + settle / frames_s)
        assert seconds + 1 < float(settings["LimitSeconds"]) < 60, (frames_s, settle, seconds)
    # A state the arena never says it showed ends the part well inside its limit, after the piece's own 2 s wait.
    shown_limit = float(re.search(r"const double DefaultShownSeconds = ([\d.]+);", cs).group(1))
    assert 2 < shown_limit < float(settings["LimitSeconds"]) / 10
    assert f'const string Header = "{",".join(led_arena.COLUMNS)}";' in cs
    assert 'Path.Combine(check.Folder, arena + ".csv")' in cs and led_arena.path(Path("C:/c/20261216-120000"), "LedArena-Main").name == "LedArena-Main.csv"
    top = [e.findtext(W + "Name") or e.get("Path") for e in wf.root.find(W + "Workflow").find(W + "Nodes")]
    assert top.index("LedArenaTiles") == top.index("CoenRigs.Blocks:ArenaHardwareTaps.bonsai") + 1 < top.index("LiveView")


@pytest.mark.parametrize("name", KINDS)
def test_checks_folder_is_a_launch_property_into_the_check_and_part_kinds_names_the_parts(name):
    # The contract (plan v9, 14 Dec 2026): ChecksFolder replaces RawFile and Devices; PartKinds names the kinds the
    # workflow has a part for, each reporting on CheckPartDone; the box has none.
    wf = lint.Workflow(ROOT, name)
    text = (ROOT / "src" / name).read_text(encoding="utf-8-sig")
    assert re.findall(r'<Property Name="(\w+)"', text.split("CoenRigs.Devices:PreflightChecks.bonsai")[0])[-2:] == ["ChecksFolder", "TaskPath"]
    assert "RawFile" not in text and '"Devices"' not in text and "ExperimentGo" not in text
    (checks,) = [e for e in wf.root.iter(W + "Expression") if e.get("Path") == lint.PREFLIGHT_CHECKS]
    assert checks.findtext(W + "ChecksFolder") == "preflight\\checks"
    assert (checks.findtext(W + "PartKinds") or "") == PART_KINDS[name]
    done = re.findall(r'"dev:PartDone">\s*<dev:Kind>(\w+)</dev:Kind>', text)
    kinds = re.findall(r'"dev:ChecksOfKind">\s*<dev:Kind>(\w+)</dev:Kind>', text)
    assert sorted(done) == sorted(filter(None, PART_KINDS[name].split(",")))
    assert set(kinds) == set(done), "a part runs on its own kind's checks"



BY_HAND = {"SyncSquare": "ProjectorTiming", "WhiteField": "WhiteField", "PlaySpeakers": "SpeakerTest",
           "MaskingLight": "MaskingLight"}


def test_the_dome_s_by_hand_commands():
    # Plan v9 Stage B (Pip, 14 Dec 2026): the dome's own commands, declared with descriptions; each handled in its device's
    # group through UnlessChecking (dropped with a stderr line while a check runs, on CheckEvents) into a combinator that
    # never completes, so no command stream ends SyncSquare or StimulusSounds for the session. The box has none.
    wf = lint.Workflow(ROOT, "dome.bonsai")
    declared = [(p, n) for p, kind, n in lint.control_declarations(wf) if kind == "command" and p == "DomePreflight"]
    assert declared == [("DomePreflight", n) for n in BY_HAND]
    assert all(c.findtext(lint.CONTROL + "Description") for c in wf.root.iter(lint.CONTROL + "Command"))
    sends = {"SyncSquare": ("p1:SyncSquareLevel", "SyncSquare"), "PlaySpeakers": ("p1:PlaySpeakers", "StimulusSounds"),
             "WhiteField": ("p1:WhiteFieldFrames", None), "MaskingLight": ("p1:MaskingLightWrites", "BehaviorBoard-Main.Commands")}
    for command, group_name in BY_HAND.items():
        _, nodes, edges = _group(wf, group_name)
        names = [n.findtext(W + "Name") for n in nodes]
        (on,) = [i for i, n in enumerate(nodes) if _combinator(n) == "orcl:OnCommand" and
                 n.findtext(".//{clr-namespace:CoenRigs.Control;assembly=CoenRigs.Control}Name") == command]
        assert [names[a] for a, b, _ in edges if b == on] == ["ControlEvents"]
        (unless,) = [b for a, b, _ in edges if a == on]
        assert _combinator(nodes[unless]) == "p1:UnlessChecking"
        assert nodes[unless].find(W + "Combinator").findtext(P1 + "Command") == command
        assert {label: names[a] for a, b, label in edges if b == unless}["Source2"] == "CheckEvents"
        (handler,) = [b for a, b, _ in edges if a == unless]
        combinator, subject = sends[command]
        assert _combinator(nodes[handler]) == combinator
        if subject:
            assert [(nodes[b].get(XSI), names[b]) for a, b, _ in edges if a == handler] == [("MulticastSubject", subject)]
    cs = (ROOT / "src" / "TaskLogic" / "Preflight.cs").read_text(encoding="utf-8")
    for name in ("SyncSquareLevel", "PlaySpeakers", "MaskingLightWrites"):
        body = cs.split(f"public class {name}")[1].split("\n}\n")[0]
        assert "OnCompleted" not in body, f"{name} must never complete"
    # PlaySpeakers plays the check's own bursts (TestSounds, -30 dBFS, SpeakerBuffer's -1 dBFS stop) by rig.yml's names.
    _, nodes, edges = _group(wf, "SpeakerTest")
    names = [n.findtext(W + "Name") for n in nodes]
    (play,) = [i for i, n in enumerate(nodes) if _combinator(n) == "p1:PlaySpeakers"]
    assert {label: names[a] for a, b, label in edges if b == play if label != "Source1"} == {"Source2": "SpeakerNames", "Source3": "TestSounds"}
    # The masking light is on the line rig.yml's wiring calls ZapitTrigger, for a minute at most, and a check puts it out.
    _, nodes, edges = _group(wf, "MaskingLight")
    names = [n.findtext(W + "Name") for n in nodes]
    (writes,) = [i for i, n in enumerate(nodes) if _combinator(n) == "p1:MaskingLightWrites"]
    assert {label: names[a] for a, b, label in edges if b == writes if label != "Source1"} == {
        "Source2": "ZapitTriggerLine", "Source3": "CheckStarted", "Source4": None}
    # ... and the controller's stop, sent as Stopping only because DomePreflight declares a stop delay.
    (stop,) = [a for a, b, label in edges if b == writes and label == "Source4"]
    assert _combinator(nodes[stop]) == "orcl:OnStopping" and [names[a] for a, b, _ in edges if b == stop] == ["ControlEvents"]
    (delay,) = wf.root.iter(lint.CONTROL + "StopDelaySeconds")
    assert float(delay.text) >= 0.5
    assert nodes[writes].find(W + "Combinator").findtext(P1 + "OnMs") == "60000"
    for name in ("bbox.bonsai", "arena.bonsai"):
        assert "orcl:DeclareControls" not in lint.Workflow(ROOT, name).text
        assert not set(BY_HAND) & {n for _, k, n in lint.control_declarations(lint.Workflow(ROOT, name)) if k == "command"}
