"""Whether a rig passed: one check's measurements against config/thresholds.yml.

Each check is a folder of its own (`<ChecksFolder>\\<Id>\\`, lib-coen-rigs' RunChecks), its files fixed by name. The
lib writes `raw.csv`, one row per measurement, `device,measure,value,detail`: a device that failed to open writes
`error` with the message; a Harp board `messages` and `seconds`; a camera `frames` and `seconds`; a microphone
`buffers` and `seconds`, with a burst of its audio from the workflow (`<device>.wav`, Microphone-UltraMic.wav); a
projector `frames` and `seconds`. No person is asked anything (Pip, 13 Dec 2026). A speaker array has no rows: the
microphone's recording of its bursts (`SpeakerArray.wav`) is its report, judged by `speakers`; nor has an LED arena:
the overhead camera's view of each tile lit in turn (`<device>.csv`, LedArena-Main.csv) is its report, judged by
`led_arena`. A lick detector that counts well is also held to the spouts' touches (`spout_touch`, the check's
LickTouches.csv): the person at the rig touches each spout, and a touch on one must not register on the other (a water
bridge), the one thing the check asks of a person. Every device rig.yml
declares must report, and nothing else may: a missing or extra device fails the check, so a workflow that starts the
wrong branches never passes. The Zapit camera that counts well is
also held to the masking light (`masking_light`, the check's MaskingLight.csv) on a rig whose wiring lights one. A
projector is also held to its timing (`projector_timing`: the sync square read back
through the photodiode, `ProjectorTiming.csv`, and the display mode, `Display.json`), each layer its own line in its
entry's `timing`: the photodiode seeing the square is what shows the picture reaches the screen. A file missing from
the folder is not recorded: every file in it is the check's own, so none is held to an age. The verdict of the check
alone is written beside its files as `record.json`, its history: app-rig-control keeps and prunes by it.
"""

import csv
import hashlib
import json
import subprocess
import wave
from datetime import datetime, timezone
from pathlib import Path

import yaml

from coen_qc_preflight_rig import led_arena, masking_light, microphone, projector_timing, speakers, spout_touch
from coen_qc_preflight_rig.plan import Planned, plan
from coen_qc_preflight_rig.rig import load
from coen_rigs.components.video import PylonCamera
from coen_rigs.rigs import pfs
from coen_rigs.rigs.lab_rig import LabRig


def read_raw(path: Path) -> dict[str, dict[str, tuple[str, str]]]:
    """{device: {measure: (value, detail)}}; a later row for the same measure wins."""
    rows: dict[str, dict[str, tuple[str, str]]] = {}
    with open(path, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            rows.setdefault(row["device"], {})[row["measure"]] = (row.get("value") or "", row.get("detail") or "")
    return rows


def _number(measures: dict, key: str) -> float | None:
    try:
        return float(measures[key][0])
    except (KeyError, ValueError):
        return None


MESSAGES_SECONDS = 5  # minMessages is a count over this long (app-rig-control preflight.CHECK_SECONDS)


def _messages(measures: dict, least: float) -> str:
    """A Harp board's count held to `least` in MESSAGES_SECONDS, scaled to the seconds it was counted."""
    n, seconds = _number(measures, "messages") or 0, _number(measures, "seconds")
    if not seconds:
        return f"{n:g} messages, with no seconds to judge them by"
    need = least * seconds / MESSAGES_SECONDS
    return "" if n >= need else f"{n:g} messages in {seconds:g} s, {round(need, 2):g} needed"


def _trigger_hz(rig: LabRig, camera: str) -> float | None:
    """The frame rate `camera` should run at: the frequency of the board trigger whose wiring line (CameraTrigger, DO0
    or DO1) names it in targets, as CoenRigs.Devices CameraTrigger finds it at Start."""
    for board in rig.behavior_board.values():
        trigger = board.camera_trigger_controller
        for output, field in enumerate(("do0", "do1")):
            line = getattr(board.wiring, field, None) if board.wiring else None
            if trigger is not None and line is not None and line.device == "CameraTrigger" and camera in (line.targets or []):
                return float(trigger.trigger0_frequency if output == 0 else trigger.trigger1_frequency)
    return None


def _free_running_hz(camera: PylonCamera, rig_dir: Path | None) -> float | None:
    """The rate a PylonCamera no trigger line names runs at: its .pfs's AcquisitionFrameRate with every TriggerMode
    Off (lib's reader), the pfsPath resolved against rig.yml's folder as lib resolves it; None when unreadable."""
    if rig_dir is None:
        return None
    try:
        plain, selected, _ = pfs.read(Path(rig_dir) / str(camera.pfs_path))
    except (OSError, ValueError):
        return None
    return pfs.free_running_hz(plain, selected)


RAW = "raw.csv"  # the lib's rows, written whole once the check is done


def raw_path(check: Path) -> Path:
    return Path(check) / RAW


RECORD = "record.json"  # the verdict of this check alone, kept with it (last.json is overwritten and merged into)


def record_path(check: Path) -> Path:
    return Path(check) / RECORD


def burst_path(check: Path, device: str) -> Path:
    """Where the workflow writes a microphone's burst: the check's `<device>.wav` (MicrophoneBurst in src\\dome.bonsai)."""
    return Path(check) / f"{device}.wav"


def _microphone(device: Planned, measures: dict, limits: dict, check: Path | None) -> str:
    """In order: its buffers arrived (a mic that cannot open, in use or at the wrong rate, stops the run at Start in
    the lib's Microphone piece, naming it, so never reaches here), the burst is recorded, full length, 1 channel and
    16 bit, not silent, and holds the mic's own noise above 24 kHz. The WAV header's rate is rig.yml's (MicrophoneBurst
    maps it), so a capture through Windows' 48 kHz shared path (2 Dec 2026) is caught by the ultrasound alone."""
    settings = device.settings
    buffers, seconds = _number(measures, "buffers"), _number(measures, "seconds")
    need = limits["minBufferFraction"] * 1000 / settings.buffer_length_ms
    rate = buffers / seconds if buffers and seconds else 0.0
    if rate < need:
        return f"{rate:.1f} buffers/s, {need:.1f} needed"
    burst = burst_path(check, device.name) if check else None
    if burst is None or not burst.is_file():
        return "no burst recorded"
    try:
        b = microphone.read(burst)
    except (wave.Error, EOFError) as error:  # not PCM at all, such as a float WAV
        return f"burst is not 16-bit PCM: {error}"
    # From the buffers themselves (AudioWriter writes their channels and depth), so these can differ from rig.yml's;
    # checked before the length, which counts 16-bit samples.
    if (b.channels, b.bits) != (1, 16):
        return f"recorded {b.channels} channel, {b.bits} bit; 1 channel, 16 bit needed"
    want = limits["minBurstFraction"] * microphone.BURST_SECONDS * settings.sample_rate
    if b.samples.size < want:
        return f"burst too short: {b.samples.size / settings.sample_rate:.2f} s, {want / settings.sample_rate:.2f} needed"
    level = microphone.level_db(b)
    if level < limits["minLevelDb"]:
        return f"silent: {level:.1f} dB above the 16-bit floor, {limits['minLevelDb']} needed"
    lo, hi = microphone.ULTRASOUND
    above = microphone.band_db(b) - microphone.floor_db()
    if above < limits["minUltrasoundDb"]:
        return f"nothing above 24 kHz: {lo // 1000}-{hi // 1000} kHz {above:.1f} dB above the 16-bit floor, {limits['minUltrasoundDb']} needed"
    return ""


def speaker_path(check: Path) -> Path:
    """Where the workflow writes the microphone's recording of the speakers' bursts (SpeakerRecording in src\\dome.bonsai)."""
    return Path(check) / "SpeakerArray.wav"


# The microphone's error when Windows lists no capture device at all (lib-coen-rigs MicrophoneCapture.FindDevice): what a
# Remote Desktop session does to the rig's audio, the UltraMic with it.
NO_CAPTURE = "WASAPI lists no capture device"
REMOTE_HINT = "; a Remote Desktop session takes the rig's audio, its microphone with it: end it and check again"


def speaker_verdict(device: Planned, planned: list[Planned], rows: dict, limits: dict, check: Path) -> tuple[str, dict]:
    """("", what was heard) when the microphone heard every rig.yml speaker's burst, else why not, naming each silent
    speaker; never "silent" when there was no microphone to listen, which says why instead. What was heard: `heard`,
    the count, and `speakers`, each {speaker, channel, heard, aboveFloorDb} in rig.yml's order, with `offsetMs` and
    `floorDb` from the recording; a first burst later than maxLatencyMs fails with its delay, `offsetMs` and `floorDb`
    kept and no speaker named."""
    named = [(str(name), s.channel) for name, s in (device.settings.speakers or {}).items()]
    mic = next((d for d in planned if d.kind == "microphone"), None)
    if mic is None:
        return "rig.yml has no microphone to hear the speakers with", {}
    error = (rows.get(mic.name) or {}).get("error")
    if error:
        said = error[1] or error[0] or "failed"
        return f"not heard: {mic.name} failed: {said}{REMOTE_HINT if NO_CAPTURE in said else ''}", {}
    wav = speaker_path(check)
    if not wav.is_file():
        return f"the bursts were not recorded: {mic.name} recorded nothing in the check", {}
    try:
        b = microphone.read(wav)
    except (wave.Error, EOFError) as error:
        return f"the bursts' recording is not 16-bit PCM: {error}", {}
    if (b.channels, b.bits) != (1, 16):
        return f"the bursts' recording is {b.channels} channel, {b.bits} bit; 1 channel, 16 bit needed", {}
    band = tuple(limits["bandHz"])
    heard = speakers.hear(b.samples, b.rate, len(named), band)
    if heard is None:
        need = speakers.needed_seconds(len(named))
        return f"the bursts' recording is {b.samples.size / b.rate:.2f} s, {need:.2f} needed for {len(named)} speakers", {}
    if heard.offset_ms > limits["maxLatencyMs"] and max(heard.above_db) >= limits["minAboveFloorDb"]:
        # bursts heard, too late for their slots to be told from their neighbours': no speaker named. Nothing heard at
        # any delay is said below as every speaker silent, the room's level with it.
        return (f"Sound Delay {heard.offset_ms:.0f} ms, Over {limits['maxLatencyMs']:g} ms",
                {"offsetMs": heard.offset_ms, "floorDb": round(heard.floor_db, 1)})
    each = [{"speaker": name, "channel": channel, "heard": above >= limits["minAboveFloorDb"], "aboveFloorDb": round(above, 1)}
            for (name, channel), above in zip(named, heard.above_db)]
    found = {"heard": sum(s["heard"] for s in each), "speakers": each, "offsetMs": heard.offset_ms,
             "floorDb": round(heard.floor_db, 1)}
    silent = [f"{s['speaker']} (channel {s['channel']})" for s in each if not s["heard"]]
    if not silent:
        return "", found
    why = f"{found['heard']} of {len(named)} speakers heard; silent: {', '.join(silent)}"
    if not found["heard"]:  # nothing over the room: say how loud the room was
        why += (f" ({band[0] / 1000:g}-{band[1] / 1000:g} kHz never {limits['minAboveFloorDb']} dB over the room's "
                f"{heard.floor_db:.0f} dB)")
    return why, found


def device_verdict(device: Planned, measures: dict | None, limits: dict, rig: LabRig, check: Path | None = None,
                   rig_dir: Path | None = None) -> str:
    """"" when the device passed, else why not, as a sentence fragment. check: the check's folder, holding a
    microphone's burst; rig_dir: rig.yml's folder, against which a free-running camera's pfsPath resolves."""
    if not measures:
        return "did not report"
    if "error" in measures:
        return measures["error"][1] or measures["error"][0] or "failed"
    if "minFrameRate" in limits:  # frames drawn, as the projector's; its timing lines then decide (add_timing)
        frames, seconds = _number(measures, "frames"), _number(measures, "seconds")
        rate = frames / seconds if frames and seconds else 0.0
        return "" if rate >= limits["minFrameRate"] else f"{rate:.1f} frames/s drawn, {limits['minFrameRate']} needed"
    if "minBufferFraction" in limits:
        return _microphone(device, measures, limits, check)
    if "minMessages" in limits:
        return _messages(measures, limits["minMessages"])
    if "minRateFraction" in limits:
        # A camera a CameraTrigger line names runs at that trigger; a PylonCamera no line names runs free at its .pfs's
        # rate, held to its own fraction.
        frames, seconds = _number(measures, "frames"), _number(measures, "seconds")
        hz, fraction = _trigger_hz(rig, device.name), limits["minRateFraction"]
        camera = getattr(device.settings, "root", device.settings)  # a RigCamera holds its kind's entry
        free = hz is None and isinstance(camera, PylonCamera)
        if free:
            hz, fraction = _free_running_hz(camera, rig_dir), limits["freeRunningRateFraction"]
        if not frames or not seconds or not hz:
            if not frames:
                return "no frames"
            if free:
                return f"{device.name} runs free but {camera.pfs_path} gives no AcquisitionFrameRate to judge by"
            return "no trigger frequency to judge by"
        rate = frames / seconds
        need = fraction * hz
        return "" if rate >= need else f"{rate:.1f} frames/s, {need:.1f} needed"
    return f"no threshold for {device.kind}"


def add_timing(entry: dict, lines: dict) -> None:
    """The projector's entry with its timing (`timing`: display, bonsai, photodiode, light, each {ok, why, numbers}),
    failed by any failed line, its why after the projector's own."""
    entry["timing"] = lines
    if why := projector_timing.verdict(lines):
        entry["ok"], entry["why"] = False, "; ".join(w for w in (entry["why"], why) if w)


def check_commit(clone: Path) -> str:
    """The last commit that changed the check (src, config), never its packages (src/Extensions.csproj): what
    app-rig-control's gate compares, so the lab's package bumps leave a pass standing; "" without git."""
    try:
        done = subprocess.run(["git", "-C", str(clone), "log", "-1", "--format=%H", "--", "src", "config",
                               ":(exclude)src/Extensions.csproj"],
                              capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""


def judge(rig_yml: Path, check: Path, thresholds: Path, rig_name: str, commit: str, only: list[str] | None = None) -> dict:
    """The pass record of one check's folder: what the app-rig-control gate reads. Dated by its raw.csv, when it was
    measured; `checks` names the check (its folder's name, its Id). only: a retest's devices (the check's Devices), the
    only ones judged, so the others' absence fails nothing."""
    rig = load(rig_yml)
    limits = yaml.safe_load(Path(thresholds).read_text(encoding="utf-8")) or {}
    raw = raw_path(check)
    rows = read_raw(raw)
    planned = plan(rig)
    judged = planned
    if only:
        unknown = [name for name in only if name not in {d.name for d in planned}]
        if unknown:
            raise FullCheckNeeded(f"rig.yml has no {', '.join(unknown)}")
        judged = [d for d in planned if d.name in only]
    devices = []
    touches = spout_touch.read(check)  # the spouts' touches, None where the check wrote none
    spouts = [d.name for d in planned if d.kind == "licketySplit"]
    for device in judged:
        found = {}
        if device.kind == "speakerArray":  # heard by the microphone, its bursts' recording its report
            why, found = speaker_verdict(device, planned, rows, limits.get(device.kind) or {}, check)
        elif device.kind == "ledArena":  # each tile lit for the overhead camera, its rows its report
            why, found = led_arena.verdict(device, limits.get(device.kind) or {}, check, rows.get(device.name))
        else:
            why = device_verdict(device, rows.get(device.name), limits.get(device.kind) or {}, rig, check, Path(rig_yml).parent)
            if device.kind == "licketySplit" and not why:  # counted, then touched with no bridge (spout_touch)
                why, found = spout_touch.verdict(device.name, spouts, touches, limits["lickCrosstalk"]["windowMs"],
                                                 limits["spoutTouch"], [d.name for d in judged])
            if device.name == masking_light.CAMERA and not why and masking_light.wired(rig):  # the light it sees
                why, found = masking_light.verdict(check, limits["maskingLight"])
        devices.append({"device": device.name, "ok": not why, "why": why, **found})
    for extra in sorted(set(rows) - {d.name for d in planned}):
        devices.append({"device": extra, "ok": False, "why": "checked, but rig.yml does not declare it"})
    for device, entry in zip(judged, devices):
        if device.kind == "projector":  # where its latency comes from, each layer its own line (Pip, 13 Dec 2026)
            add_timing(entry, projector_timing.judge(check, rig, limits["projectorTiming"]))
    return {
        "rig": rig_name,
        "at": datetime.fromtimestamp(Path(raw).stat().st_mtime, timezone.utc).isoformat(timespec="seconds"),
        "passed": bool(devices) and all(d["ok"] for d in devices),
        "rigYmlSha256": hashlib.sha256(Path(rig_yml).read_bytes()).hexdigest(),
        "checkCommit": commit,
        "checks": [Path(check).name],
        "devices": devices,
    }


class FullCheckNeeded(Exception):
    """Why a retest cannot stand on the last record: the app asks for a full Preflight Check."""


def retest(previous: Path, fresh: dict) -> dict:
    """The last record with the retested devices' entries replaced by the fresh ones (each with `retestedAt`, when
    they were measured), `passed` recomputed, `retested` accumulating the names, `checks` the retest's Id, and the
    full check's `at`, `rigYmlSha256` and `checkCommit` kept, so a retest never extends the 18 h window (Pip, 14 Dec
    2026). Refused when the last record is missing or unreadable, has no `checks` (made before checks had folders),
    or was made against another rig.yml or another check."""
    try:
        last = json.loads(Path(previous).read_text(encoding="utf-8"))
        entries = list(last["devices"])
        last["at"]
    except FileNotFoundError:
        raise FullCheckNeeded(f"there is no earlier record ({previous})") from None
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise FullCheckNeeded(f"the earlier record does not read ({error})") from None
    if not isinstance(last.get("checks"), list) or not last["checks"]:
        raise FullCheckNeeded("the earlier record names no check it was judged from")
    if last.get("rigYmlSha256") != fresh["rigYmlSha256"]:
        raise FullCheckNeeded("rig.yml has changed since the last full check")
    if last.get("checkCommit") != fresh["checkCommit"]:
        raise FullCheckNeeded("the check has changed since the last full check")
    new = {d["device"]: {**d, "retestedAt": fresh["at"]} for d in fresh["devices"]}
    merged = [new.pop(d["device"], d) for d in entries] + list(new.values())
    retested = list(last.get("retested") or [])
    retested += [d["device"] for d in fresh["devices"] if d["device"] not in retested]
    checks = list(last["checks"]) + [c for c in fresh["checks"] if c not in last["checks"]]
    return {**last, "passed": bool(merged) and all(d["ok"] for d in merged), "devices": merged, "retested": retested,
            "checks": checks}


def write(record: dict, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    tmp.write_text(json.dumps(record, indent=2), encoding="utf-8")
    tmp.replace(out)
