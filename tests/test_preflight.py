"""The lab rig model on real rig.yml files (each rig's K:\\config\\machines\\<RIG>\\rig.yml, every rig that has a complete one), the plan, and the judge."""

import json
import re
from pathlib import Path

import numpy as np
import pydantic
import pytest
import yaml
from coen_rigs.components import Microphone

from coen_qc_preflight_rig import judge, led_arena, plan, rig

FIXTURES = Path(__file__).parent / "fixtures"
THRESHOLDS = Path(__file__).parents[1] / "config" / "thresholds.yml"
DOME = ["BehaviorBoard-Main", "TimestampGeneratorGen3-Main", "StepperDriver-A", "StepperDriver-B",
        "LicketySplit-Left", "LicketySplit-Right", "Camera-Face", "Camera-Pupil", "Camera-Body",
        "SpeakerArray", "Projector"]
DOMES = ["GREEN-DOME-1", "GREEN-DOME-2", "BLUE-OPTO-1", "BLUE-OPTO-2"]
BBOXES = ["BBOX-1"]  # BBOX-2's still has CHANGE-ME for its board and camera
ARENAS = ["PINK-ACUTE"]  # invented ports and serials: the arena's rig.yml is not on the share yet
ZAPIT_DOME = DOME[:9] + ["Camera-Zapit"] + DOME[9:]  # BLUE-OPTO-2: its camera: zapit: entry is one more camera


@pytest.mark.parametrize("name", DOMES)
def test_a_dome_plans_every_device(name):
    assert [d.name for d in plan.plan(rig.load(FIXTURES / f"{name}.yml"))] == (ZAPIT_DOME if name == "BLUE-OPTO-2" else DOME)


@pytest.mark.parametrize("name", DOMES + BBOXES + ARENAS)
def test_a_fixture_is_a_valid_lab_rig(name):
    from coen_rigs.rigs.lab_rig import LabRig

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


def _raw(check, rows):
    """A check's folder: its raw.csv rows, with a projector's timing, the spouts' touches and the masking light's
    flashes that pass (test_projector_timing, test_spout_touch and test_masking_light test them)."""
    from test_masking_light import write_good as flashed
    from test_projector_timing import write_good
    from test_spout_touch import write_good as touched

    check.mkdir(parents=True, exist_ok=True)
    write_good(check)
    touched(check)
    flashed(check)
    judge.raw_path(check).write_text("device,measure,value,detail\n" + "".join(",".join(r) + "\n" for r in rows), encoding="utf-8")
    return check


GOOD_BBOX = [("BehaviorBoard-Main", "messages", "5250", ""), ("BehaviorBoard-Main", "seconds", "5", ""),
            ("Camera-Overhead", "frames", "250", ""), ("Camera-Overhead", "seconds", "5", "")]


def _boards(names):
    """Harp boards that count well over the check's 5 s."""
    return [(d, m, v, "") for d in names for m, v in (("messages", "5250"), ("seconds", "5"))]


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


def test_a_lick_detector_passes_on_3_heartbeats_in_a_real_window_and_fails_on_2():
    # Its 1 Hz heartbeat: healthy checks count 5 in 5.00 to 5.08 s; 3 is one lost heartbeat below the 4 timing alone can give.
    limits = yaml.safe_load(THRESHOLDS.read_text(encoding="utf-8"))["licketySplit"]

    def why(n, seconds):
        return judge.device_verdict(plan.Planned("licketySplit", "main", None), {"messages": (str(n), ""), "seconds": (seconds, "")}, limits, None)

    assert why(5, "5.073") == "" and why(3, "5.002") == "" and why(3, "5.08") == ""
    assert why(2, "5.002") == "2 messages in 5.002 s, 2.5 needed" and why(1, "5") and why(0, "5")
    assert why(12, "20") == "" and why(9, "20") == "9 messages in 20 s, 10 needed"


def test_bbox_1_s_recorded_slow_counts_fail_and_its_lowest_healthy_one_passes(tmp_path):
    # BBOX-1's checks: 14 Dec 2026's seven failures gave 46.4 to 47.3 frames/s, every other check 49.8 or more.
    for frames, seconds, why in (("234", "5.038", "46.4 frames/s, 49.0 needed"), ("238", "5.027", "47.3 frames/s, 49.0 needed"),
                                 ("250", "5.016", "")):
        rows = GOOD_BBOX[:2] + [("Camera-Overhead", "frames", frames, ""), ("Camera-Overhead", "seconds", seconds, "")]
        assert _judge(tmp_path, rows)["devices"][1]["why"] == why


@pytest.mark.parametrize("kind, healthy, least", [
    ("behaviorBoard", ("5231", "5.002"), 2500), ("timestampGeneratorGen3", ("5016", "5.017"), 2500),
    ("stepperDriver", ("1009", "5.029"), 500)])
def test_a_harp_board_is_held_to_about_half_its_fewest_healthy_messages(kind, healthy, least):
    # healthy: that kind's lowest rate on a rig's healthy check, 15 Nov to 31 Dec 2026 (messages, seconds).
    limits = yaml.safe_load(THRESHOLDS.read_text(encoding="utf-8"))[kind]

    def why(n, seconds="5"):
        return judge.device_verdict(plan.Planned(kind, "main", None), {"messages": (str(n), ""), "seconds": (seconds, "")}, limits, None)

    assert why(*healthy) == ""
    assert why(least) == "" and why(least - 1) == f"{least - 1} messages in 5 s, {least} needed"
    assert why(1) and why(0)  # a nearly dead board, which 1 message had passed
    # A longer countSeconds needs as many more: the same rate, the same verdict
    assert why(4 * least, "20") == "" and why(4 * least - 1, "20") == f"{4 * least - 1} messages in 20 s, {4 * least} needed"
    assert judge.device_verdict(plan.Planned(kind, "main", None), {"messages": (healthy[0], "")}, limits, None).endswith(
        "messages, with no seconds to judge them by")


def test_a_camera_is_judged_by_the_trigger_its_wiring_line_names(tmp_path):
    # A camera on DO1 runs at trigger1Frequency (CoenRigs.Devices CameraTrigger), not the board's trigger0Frequency.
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


ARENA = ["BehaviorBoard-Main", "TimestampGeneratorGen3-Main", "LicketySplit-Left", "LicketySplit-Right", "Camera-Overhead"]
GOOD_ARENA = [(d, m, v, "") for d in ARENA[:4] for m, v in (("messages", "5250"), ("seconds", "5"))] + \
             [("Camera-Overhead", "frames", "250", ""), ("Camera-Overhead", "seconds", "5", "")]


# PINK-ACUTE on 18 Dec 2026 (its LED map calibration): dark level 112 with the room lit, nothing seen at brightness 1 to 32,
# every tile peaking 199 to 255 at 64, so the search finds brightness 64 and threshold 156.
SEARCH = {"brightness": "64", "threshold": "156", "darkLevel": "112"}
# Each shape of LedArena-Main.csv the judge reads (led_arena.read).
SHAPES = {"confirmed": led_arena.COLUMNS, "unpaired": led_arena.UNPAIRED_COLUMNS, "unconfirmed": led_arena.UNCONFIRMED_COLUMNS, "older": led_arena.OLD_COLUMNS}


def _tiles(check, lit=None, places=None, off_pixels=0, off_after=None, camera=None, extra=(), overlap=None, zones=None,
           shape="confirmed"):
    """A check's LedArena-Main.csv as LedArenaTiles writes it for PINK-ACUTE's 25 tiles (Preflight.cs TileCheck): the
    search's rows (every tile off, tile01 dim at rig.yml's brightness 10, then each tile at 64, SEARCH), then every tile
    off, then each tile lit and off again, a frame each 0.1 s, then a zone row a tile; each tile `lit` (pixels above the
    threshold, 300 by default) at its rig.yml place in cm (`places` moves one), seen through `camera` (cm to pixels, 10
    pixels a cm, the floor's yCm down the image, by default), `overlap` giving a tile (overlapPixels, overlapTile), `zones`
    its zone pixels (100 by default), every off frame `off_pixels` (`off_after` gives the one after a tile its own);
    `extra` rows appended. shape: SHAPES' name for the file's columns, "older" as a check before 18 Dec 2026 wrote it
    (no search, pixels above rig.yml's tileMapping.threshold), "unconfirmed" as one on 18 Dec 2026 before the arena's
    confirmation was waited for (no shownHarpTime)."""
    from coen_qc_preflight_rig import led_arena

    arena = rig.load(FIXTURES / "PINK-ACUTE.yml").led_arena["main"]
    lit, places, off_after, overlap, zones = lit or {}, places or {}, off_after or {}, overlap or {}, zones or {}
    camera = camera or (lambda x, y: (x * 10, y * 10))  # upright over the floor: xCm right, yCm down the image
    columns = SHAPES[shape]
    old = shape == "older"
    blank = dict.fromkeys(led_arena.COLUMNS, "")
    rows, t = [], 0.0
    if not old:
        search = blank | {"state": "search", "width": "720", "height": "540", "meanLevel": "112.4", "darkLevel": "112"}
        rows += [search | {"brightness": "10"}, search | {"tile": "tile01", "brightness": "10", "peak": "0"},
                 search | {"brightness": "64"}]
        for name in arena.tiles:
            rows += [search | {"tile": name, "brightness": "64", "peak": "230"}, search | {"brightness": "64"}]

    def frame(state, tile="", pixels=0, at=None):
        nonlocal t
        t += 0.1
        row = blank | {"state": state, "tile": tile, "sentHarpTime": f"{t - 0.1:.6f}", "shownHarpTime": f"{t - 0.08:.6f}", "shownFrame": str(len(rows) + 8),
                       "frameHarpTime": f"{t:.6f}", "width": "720", "height": "540", "meanLevel": "12.5", "pixelsAbove": str(pixels)}
        if not old:
            row |= SEARCH | ({"peak": "230"} if state == "lit" else {})
        if pixels and at:
            row |= {"centroidX": f"{at[0]:g}", "centroidY": f"{at[1]:g}", "left": str(int(at[0]) - 5), "top": str(int(at[1]) - 5),
                    "right": str(int(at[0]) + 5), "bottom": str(int(at[1]) + 5)}
        if state == "lit":
            shared, earlier = overlap.get(tile, (0, ""))
            row |= {"overlapPixels": str(shared), "overlapTile": earlier}
        rows.append(row)

    frame("off", pixels=off_pixels)
    for name, tile in arena.tiles.items():
        frame("lit", name, lit.get(name, 300), camera(*places.get(name, (tile.x_cm, tile.y_cm))))
        frame("off", pixels=off_after.get(name, off_pixels))
    rows += [blank | {"state": "zone", "tile": name, "zonePixels": str(zones.get(name, 100))} for name in arena.tiles]
    rows += [blank | r for r in extra]
    check.mkdir(parents=True, exist_ok=True)
    with open(led_arena.path(check, "LedArena-Main"), "w", newline="", encoding="utf-8") as f:
        f.write(",".join(columns) + "\n" + "".join(",".join(r[c] for c in columns) + "\n" for r in rows))
    return rows


def _arena(tmp_path, rows, tiles=True, **lit):
    """PINK-ACUTE's check with `rows` in raw.csv and, with `tiles`, its LED arena's rows (_tiles(**lit))."""
    check = _raw(tmp_path, rows)
    if tiles:
        _tiles(check, **lit)
    return judge.judge(FIXTURES / "PINK-ACUTE.yml", check, THRESHOLDS, "PINK-ACUTE", "abc")


def _arena_why(record):
    return {d["device"]: d.get("why") for d in record["devices"] if not d["ok"]}


def test_the_arena_plans_its_counted_devices_and_its_led_arena():
    # The LED arena (ledArena: main:) is a preflight kind with no count (lib-coen-rigs PREFLIGHT_NOT_COUNTED): its row is
    # LedArena-Main, after the counted devices, judged from its part's file.
    loaded = rig.load(FIXTURES / "PINK-ACUTE.yml")
    assert loaded.led_arena
    assert [d.name for d in plan.plan(loaded)] == ARENA + ["LedArena-Main"]


@pytest.mark.parametrize("shape,levels,peak", [
    ("confirmed", (64, 156, 112), 230),  # the brightness, threshold and dark level the check's search found
    ("unpaired", (64, 156, 112), 230),  # a check of 18 to 19 Dec 2026 that took any Bitmask shown line still judges
    ("unconfirmed", (64, 156, 112), 230),  # a check of 18 Dec 2026 that counted settleFrames from the send still judges
    ("older", (None, None, None), None),  # a check before 18 Dec 2026, which recorded none, still judges
], ids=["searched", "unpaired-check", "unconfirmed-check", "older-check"])
def test_an_arena_that_works_passes(tmp_path, shape, levels, peak):
    record = _arena(tmp_path, GOOD_ARENA, shape=shape)
    assert record["passed"], record
    assert [d["device"] for d in record["devices"]] == ARENA + ["LedArena-Main"]
    arena = record["devices"][-1]
    assert (arena["brightness"], arena["threshold"], arena["darkLevel"]) == levels
    assert (arena["lit"], arena["offPixels"], len(arena["tiles"])) == (25, 0, 25)
    assert (arena["cameraRotationDeg"], arena["mirrored"]) == (0.0, False)
    assert arena["tiles"][0] == {"tile": "tile01", "lit": True, "pixelsAbove": 300, "peak": peak, "centroidX": 50.0,
                                 "centroidY": 50.0, "overlapPixels": 0, "overlapTile": "", "zonePixels": 100,
                                 "placeErrorCm": 0.0}
    json.dumps(record)  # the record's JSON takes every value


def test_an_arena_lick_detector_that_did_not_report_fails(tmp_path):
    rows = [r for r in GOOD_ARENA if r[0] != "LicketySplit-Right"]
    record = _arena(tmp_path, rows)
    assert not record["passed"]
    assert _arena_why(record) == {"LicketySplit-Right": "did not report"}


@pytest.mark.parametrize("shape,above", [
    ("confirmed", "the check's threshold 156 (at brightness 64)"),
    ("older", "rig.yml's tileMapping.threshold 128, as this older check counted"),
], ids=["searched", "older-check"])
def test_each_dark_tile_is_named(tmp_path, shape, above):
    # Fewer than minLitPixels above the threshold the check found (an older check: rig.yml's fixed one): a tile that did
    # not light, or lit too dim for the task to map.
    record = _arena(tmp_path, GOOD_ARENA, lit={"tile07": 0, "tile12": 49}, shape=shape)
    assert _arena_why(record) == {"LedArena-Main": f"23 of 25 tiles lit; dark: tile07, tile12 (fewer than 50 pixels above "
                                                   f"{above})"}
    assert [t["tile"] for t in record["devices"][-1]["tiles"] if not t["lit"]] == ["tile07", "tile12"]


def test_two_tiles_at_one_place_are_named(tmp_path):
    # tile10 seen where tile09 is (two tiles' LEDs swapped onto one place, or one tile's light reaching the next).
    record = _arena(tmp_path, GOOD_ARENA, places={"tile10": (35.3, 15.2)})
    assert _arena_why(record) == {"LedArena-Main": "tile09 and tile10 at one place (3.6 pixels apart); tile10 seen 9.7 cm from "
                                                   "its place"}


def test_the_task_s_rules_are_its_own_numbers():
    # coen-arena-localization TileMapper.cs: TileMapping.MaxSharedLitFraction 0.05, MinZoneMedianFraction 0.7; the two move together.
    limits = yaml.safe_load(THRESHOLDS.read_text(encoding="utf-8"))["ledArena"]
    assert (limits["maxSharedLitFraction"], limits["minZoneMedianFraction"]) == (0.05, 0.7)
    assert "maxOffPixels" not in limits and "maxOverlapPixels" not in limits


@pytest.mark.parametrize("shared,why", [
    (15, None),  # 5% of 300: a shared border, which the task maps
    (16, "tile03 lights 16 of its 300 pixels tile02 lit, over the 5% a shared border may"),
])
def test_a_tile_sharing_over_5_percent_of_its_pixels_fails_as_in_the_task(tmp_path, shared, why):
    # The task's mapper stops on a tile more than MaxSharedLitFraction of whose lit pixels an earlier tile took.
    record = _arena(tmp_path, GOOD_ARENA, overlap={"tile03": (shared, "tile02")})
    assert _arena_why(record) == ({"LedArena-Main": why} if why else {})


@pytest.mark.parametrize("zone,why", [
    (70, None),  # 70% of the median 100
    (69, "tile08 (69 zone pixels) under 70% of the median tile's zone (100 pixels): light with every tile off across a "
         "tile's edge, or the tile dim or partly hidden"),
])
def test_a_zone_under_70_percent_of_the_median_fails_as_in_the_task(tmp_path, zone, why):
    # The task's SmallZones: a tile's zone (its pixels' hull, TileMap) under MinZoneMedianFraction of the median refuses Ready.
    record = _arena(tmp_path, GOOD_ARENA, zones={"tile08": zone})
    assert _arena_why(record) == ({"LedArena-Main": why} if why else {})
    assert record["devices"][-1]["tiles"][7]["zonePixels"] == zone


def test_light_with_every_tile_off_is_recorded_never_failed(tmp_path):
    # The task leaves out every pixel already above the threshold with every tile off (a status light, a reflection, a tile's
    # light outlasting settleFrames), so the preflight does too: the zone rule catches one that takes part of a tile.
    record = _arena(tmp_path, GOOD_ARENA, off_pixels=40, off_after={"tile04": 90})
    assert record["passed"], record
    assert record["devices"][-1]["offPixels"] == 90


def _turned(degrees):
    """A camera turned so the floor's +x points `degrees` counterclockwise on screen, unmirrored, 8 pixels a cm."""
    c, s = np.cos(np.radians(degrees)), np.sin(np.radians(degrees))
    return lambda x, y: (300 + 8 * (x * c + y * s), 300 + 8 * (-x * s + y * c))


ROW_BY_ROW = "; with this many wrong the names may be the wrong ones: check the layout row by row"


@pytest.mark.parametrize("camera", [None, _turned(7)], ids=["upright", "askew-7"])
@pytest.mark.parametrize("places,why,errors", [
    # Their LED runs swapped in the wiring or in rig.yml: each lights alone, each at the other's place.
    ({"tile07": (35, 15), "tile09": (15, 15)}, "tile07 and tile09 look swapped", {"tile07": 20.0, "tile09": 20.0, "tile01": 0.0}),
    ({"tile12": (25, 25), "tile13": (15, 25)}, "tile12 and tile13 look swapped", {"tile12": 10.0, "tile13": 10.0, "tile01": 0.0}),
    # The far corners, each with the leverage to turn a least-squares fit through it (the task-side review, 18 Dec 2026).
    ({"tile01": (45, 45), "tile25": (5, 5)}, "tile01 and tile25 look swapped", {"tile01": 56.57, "tile25": 56.57, "tile13": 0.0}),
    # Row 1 each one tile to the right (a firstLed off by a tile's LEDs): the old fit put them at exactly 5.0 cm.
    ({f"tile{n:02d}": (10 * n + 5, 5) for n in range(1, 6)},
     "5 tiles are not where rig.yml puts them, starting with tile01, tile02, tile03, tile04" + ROW_BY_ROW,
     {"tile01": 10.0, "tile05": 10.0, "tile06": 0.0}),
    # The same with tile06 dark: the old fit, from every tile, bent to the shifted row and named row 2 (tile07 to tile10
    # seen 5.4 to 6.0 cm off) while row 1 passed.
    ({f"tile{n:02d}": (10 * n + 5, 5) for n in range(1, 6)} | {"tile06": None},
     "24 of 25 tiles lit; dark: tile06 (fewer than 50 pixels above the check's threshold 156 (at brightness 64)); 5 tiles "
     "are not where rig.yml puts them, starting with tile01, tile02, tile03, tile04" + ROW_BY_ROW,
     {"tile01": 10.0, "tile05": 10.0, "tile07": 0.0, "tile06": None}),
    ({"tile13": (37.3, 25)}, "tile13 seen 12.3 cm from its place", {"tile13": 12.3, "tile12": 0.0}),
    # Two corners seen off (light at the image's edge): the far one cannot drag the fit and hide the near one.
    ({"tile01": (0.5, 0.5), "tile25": (71.5, 53.5)}, "tile01 seen 6.4 cm from its place; tile25 seen 27.8 cm from its place",
     {"tile01": 6.36, "tile25": 27.83}),
], ids=["two-apart", "neighbours", "far-corners", "row-shifted", "row-shifted-one-dark", "one-wrong", "corners-off"])
def test_tiles_off_their_place_are_named_by_where_the_others_put_them(tmp_path, camera, places, why, errors):
    # The fit starts from the most tiles one affine map through three of them places (led_arena_fit.consensus), then drops the
    # worst by its leave-one-out residual, so wrong tiles cannot bend it, however the camera is turned. None: a dark tile.
    dark = {t: 0 for t, at in places.items() if at is None}
    record = _arena(tmp_path, GOOD_ARENA, places={t: at for t, at in places.items() if at is not None}, camera=camera, lit=dark)
    assert _arena_why(record) == {"LedArena-Main": why}
    found = {t["tile"]: t["placeErrorCm"] for t in record["devices"][-1]["tiles"]}
    assert {t: found[t] for t in errors} == errors
    assert record["devices"][-1]["cameraRotationDeg"] == (0.0 if camera is None else 7.0)


def _way(what, turn, mirrored=False, row="", column=""):
    """The way-round problem as led_arena.way_round words it (app-rig-control led_map.way_round's words)."""
    said = [f"rig.yml's first row, tile01 to tile05, runs {row}"] if row else []
    said += [f"its first column, tile01 to tile21, runs {column}"] if column else []
    return ((", and ".join(said) + ": " if said else "") + f"rig.yml's tiles are {what} against the camera (the fit "
            f"{'mirrored, ' if mirrored else ''}turned {turn} degrees, not within maxRotationDeg (10) of 0); renumber "
            "rig.yml's tiles as the camera sees the floor, tile01 top left, left to right, row by row (or fix the strip's "
            "wiring to match)")


@pytest.mark.parametrize("camera,seen_as,why", [
    (_turned(7), (7.0, False), None),  # a camera mounted a little askew
    (_turned(-7), (-7.0, False), None),
    (_turned(28.6), (28.6, False), _way("turned 29 degrees", 29)),
    (_turned(90), (90.0, False), _way("turned a quarter turn counterclockwise", 90, row="up the image, not across to the right",
                                      column="across to the right, not down the image")),
    (_turned(-90), (-90.0, False), _way("turned a quarter turn clockwise", -90, row="down the image, not across to the right",
                                        column="across to the left, not down the image")),
    (lambda x, y: (600 - 10 * x, 520 - 10 * y), (180.0, False),  # the strip wired end to end reversed
     _way("turned round (180 degrees)", 180, row="across to the left, not across to the right", column="up the image, not down the image")),
    (lambda x, y: (600 - 10 * x, 30 + 10 * y), (180.0, True),
     _way("mirrored left to right", 180, True, row="across to the left, not across to the right", column="down the image")),
    (lambda x, y: (40 + 10 * x, 520 - 10 * y), (0.0, True),
     _way("mirrored top to bottom", 0, True, row="across to the right", column="up the image, not down the image")),
    (lambda x, y: (10 * y, 10 * x), (-90.0, True),  # rows for columns: PINK-ACUTE's first LED map, 18 Dec 2026
     _way("transposed", -90, True, row="down the image, not across to the right", column="across to the right, not down the image")),
], ids=["askew-7", "askew-minus-7", "turned", "quarter-ccw", "quarter-cw", "turned-round", "mirrored", "flipped", "transposed"])
def test_a_layout_turned_or_mirrored_against_the_camera_fails_saying_how_and_still_names_a_swap(tmp_path, camera, seen_as, why):
    # rig.yml's tiles are numbered as the overhead camera sees the floor, so a right rig.yml fits unmirrored and within
    # maxRotationDeg of 0 however the camera is mounted: any other view is rig.yml or the wiring against the camera.
    good = _arena(tmp_path / "good", GOOD_ARENA, camera=camera)
    assert _arena_why(good) == ({"LedArena-Main": why} if why else {})
    assert (good["devices"][-1]["cameraRotationDeg"], good["devices"][-1]["mirrored"]) == seen_as
    swapped = _arena(tmp_path / "swapped", GOOD_ARENA, camera=camera, places={"tile03": (45, 25), "tile15": (25, 5)})
    assert _arena_why(swapped) == {"LedArena-Main": (why + "; " if why else "") + "tile03 and tile15 look swapped"}


def test_the_rotation_limit_is_a_named_threshold():
    limits = yaml.safe_load(THRESHOLDS.read_text(encoding="utf-8"))["ledArena"]
    assert limits["maxRotationDeg"] == 10  # app-rig-control led_map.ROTATION_LIMIT_DEG, the task's ArenaCoordinates.MaxRotationDeg


@pytest.mark.parametrize("degrees", [0, 30, -30, 90, 150])
def test_the_view_agrees_with_app_rig_control_s_led_map(tmp_path, degrees):
    # app-rig-control led_map.py: mirrored is det < 0 of the pixel-to-cm fit, the image's y and yCm both down;
    # rotationDeg is atan2(-floor_x.y, floor_x.x) of the floor's +x as the image sees it, counterclockwise on screen.
    from coen_qc_preflight_rig import led_arena

    camera = _turned(degrees)
    centres = {f"t{n}": (10.0 * (n % 5) + 5, 10.0 * (n // 5) + 5) for n in range(25)}
    _, _, seen_as = led_arena.places({t: camera(*c) for t, c in centres.items()}, centres, 5)
    origin, along = np.array(camera(0, 0)), np.array(camera(1, 0))
    floor_x = along - origin
    reference = round(np.degrees(np.arctan2(-floor_x[1], floor_x[0])), 1)
    assert seen_as == {"cameraRotationDeg": reference, "mirrored": False}
    if degrees == 30:
        assert seen_as["cameraRotationDeg"] == 30.0
    mirrored = led_arena.places({t: camera(-c[0], c[1]) for t, c in centres.items()}, centres, 5)[2]
    assert mirrored["mirrored"] is True


@pytest.mark.parametrize("lit_tiles", [
    [f"tile{n:02d}" for n in (1, 7, 13, 19, 25)],  # the diagonal alone: a singular fit
    [f"tile{n:02d}" for n in range(1, 6)],  # row 1 alone: a strip break after its last LED
], ids=["diagonal", "one-row"])
def test_lit_tiles_on_one_line_cannot_have_their_places_checked(tmp_path, lit_tiles):
    lit = {f"tile{n:02d}": 0 for n in range(1, 26) if f"tile{n:02d}" not in lit_tiles}
    record = _arena(tmp_path, GOOD_ARENA, lit=lit)
    assert not record["passed"]
    why = _arena_why(record)["LedArena-Main"]
    assert why.startswith("5 of 25 tiles lit; dark: ")
    assert why.endswith("; the 5 lit tiles fitted lie on one line, in rig.yml or as the camera saw them: their places and "
                        "the camera's view cannot be checked")
    arena = record["devices"][-1]
    assert (arena["cameraRotationDeg"], arena["mirrored"]) == (None, None)
    assert all(t["placeErrorCm"] is None for t in arena["tiles"])
    json.dumps(record)


def test_a_lit_tile_the_others_cannot_judge_has_no_place_error(tmp_path):
    # Row 1's first four tiles and tile07 lit: without tile07 the others lie on one line and fix no fit, so nothing can say
    # where tile07 belongs (lib-coen-rigs led_arena_fit gives NaN, before 19 Dec 2026 the preflight's own fit about 0 cm).
    # Its placeErrorCm is null and it is not named, wherever it is seen; the four on the line are still judged.
    lit_tiles = ["tile01", "tile02", "tile03", "tile04", "tile07"]
    lit = {f"tile{n:02d}": 0 for n in range(1, 26) if f"tile{n:02d}" not in lit_tiles}
    for places in ({}, {"tile07": (35, 25)}):
        record = _arena(tmp_path / str(len(places)), GOOD_ARENA, lit=lit, places=places)
        why = _arena_why(record)["LedArena-Main"]
        assert why.startswith("5 of 25 tiles lit; dark: ") and "place" not in why and "line" not in why, why
        found = {t["tile"]: t["placeErrorCm"] for t in record["devices"][-1]["tiles"] if t["tile"] in lit_tiles}
        assert found == {"tile01": 0.0, "tile02": 0.0, "tile03": 0.0, "tile04": 0.0, "tile07": None}
        json.dumps(record, allow_nan=False)


def test_too_few_lit_tiles_to_check_their_places_says_so(tmp_path):
    lit = {f"tile{n:02d}": 0 for n in range(5, 26)}
    why = _arena_why(_arena(tmp_path, GOOD_ARENA, lit=lit))["LedArena-Main"]
    assert why.endswith("; 4 tiles lit with a centroid: 5 are needed to check their places against rig.yml's")


def test_places_need_distinct_rig_yml_centres():
    from coen_qc_preflight_rig import led_arena

    seen = {f"t{n}": (10.0 * n, 10.0 * (n % 3)) for n in range(6)}
    same = {f"t{n}": (5.0 * n, 0.0 if n else 5.0) for n in range(6)} | {"t1": (0.0, 5.0)}
    assert led_arena.places(seen, same, 5) == ({}, ["rig.yml puts t0 and t1 at one centre (0, 5 cm)"], {})
    line = {f"t{n}": (5.0 * n, 5.0) for n in range(6)}
    assert led_arena.places(seen, line, 5) == ({}, ["rig.yml's tile centres (xCm, yCm) lie on one line: the tiles' places "
                                                    "cannot be checked"], {})


def test_many_tiles_off_their_place_say_the_names_may_be_wrong(tmp_path):
    # Rows 1 and 2 swapped: the fit can blame the wrong row, so past four tiles the message says so.
    tiles = rig.load(FIXTURES / "PINK-ACUTE.yml").led_arena["main"].tiles
    places = {f"tile{n:02d}": (tiles[f"tile{n:02d}"].x_cm, 15) for n in range(1, 6)} | \
             {f"tile{n:02d}": (tiles[f"tile{n:02d}"].x_cm, 5) for n in range(6, 11)}
    why = _arena_why(_arena(tmp_path, GOOD_ARENA, places=places))["LedArena-Main"]
    assert re.fullmatch(r"\d+ tiles are not where rig.yml puts them, starting with tile\d\d, tile\d\d, tile\d\d, tile\d\d; with "
                        r"this many wrong the names may be the wrong ones: check the layout row by row", why), why


NO_FIT = ("no fit of the camera's view was found that places over half the tiles within maxPlaceErrorCm (5 cm) of their "
          "rig.yml places: check the layout row by row")


def test_tiles_scattered_against_rig_yml_fail_whole_naming_none():
    # Over half the tiles off any one fit: nothing says which tiles are right, so none is named.
    from coen_qc_preflight_rig import led_arena

    centres = {f"t{n}": (10.0 * (n % 5), 10.0 * (n // 5)) for n in range(25)}
    rng = np.random.default_rng(1)
    seen = {t: tuple(rng.uniform(0, 500, 2)) for t in centres}
    errors, problems, seen_as = led_arena.places(seen, centres, 5)
    assert len(errors) == 25 and problems == [NO_FIT] and seen_as == {}
    # Nor is the way round said, with no fit to say it.
    assert led_arena.way_round(centres, seen_as, 10) == ""


def test_the_fit_starts_from_the_tiles_one_map_agrees_on(tmp_path):
    # 17 of 25 tiles right, 8 seen at each other's places: dropping the worst from a fit of every tile alone stopped at half
    # the tiles with one kept tile still off, and found no fit (before 18 Dec 2026); the consensus starts from the 17.
    moved = {"tile09": "tile24", "tile02": "tile23", "tile22": "tile02", "tile04": "tile25", "tile25": "tile04",
             "tile24": "tile03", "tile03": "tile22", "tile23": "tile09"}
    tiles = rig.load(FIXTURES / "PINK-ACUTE.yml").led_arena["main"].tiles
    record = _arena(tmp_path, GOOD_ARENA, places={a: (tiles[b].x_cm, tiles[b].y_cm) for a, b in moved.items()})
    assert _arena_why(record) == {"LedArena-Main": "8 tiles are not where rig.yml puts them, starting with tile02, tile03, "
                                                   "tile04, tile09" + ROW_BY_ROW}
    errors = {t["tile"]: t["placeErrorCm"] for t in record["devices"][-1]["tiles"]}
    assert all(errors[t] == 0.0 for t in tiles if t not in moved)


def test_the_tiles_unmeasured_fail_saying_why(tmp_path):
    # No file (the part never wrote one), its error row (the camera rig.yml names is not the one measured), the lib's row
    # for a part that did not finish, and a file that is not the tile check's.
    assert _arena_why(_arena(tmp_path / "a", GOOD_ARENA, tiles=False)) == {
        "LedArena-Main": "the tiles were not measured: no LedArena-Main.csv in the check"}
    check = _raw(tmp_path / "b", GOOD_ARENA)
    from coen_qc_preflight_rig import led_arena

    led_arena.path(check, "LedArena-Main").write_text(",".join(led_arena.COLUMNS) + "\n" + "error" + "," * (len(led_arena.COLUMNS) - 1) +
                                                      "LedArena-Main's camera is Camera-Face in rig.yml\n", encoding="utf-8")
    record = judge.judge(FIXTURES / "PINK-ACUTE.yml", check, THRESHOLDS, "PINK-ACUTE", "abc")
    assert _arena_why(record) == {"LedArena-Main": "LedArena-Main's camera is Camera-Face in rig.yml"}
    assert "brightness" not in record["devices"][-1]  # nothing measured, no levels
    late = _arena(tmp_path / "c", GOOD_ARENA + [("LedArena-Main", "error", "", "its part did not finish")])
    assert _arena_why(late) == {"LedArena-Main": "its part did not finish"}
    check = _raw(tmp_path / "d", GOOD_ARENA)
    led_arena.path(check, "LedArena-Main").write_text("device,measure\n", encoding="utf-8")
    assert "LedArena-Main.csv does not read" in _arena_why(judge.judge(FIXTURES / "PINK-ACUTE.yml", check, THRESHOLDS, "PINK-ACUTE", "abc"))["LedArena-Main"]


DIM_AT_255 = ("the camera sees no tile even at brightness 255: each tile alone needs a peak grey level of 152 or more (the "
              "dark level 112 plus PeakMargin 40) and tile01 (peak 0) tile02 (peak 0) did not: check the camera's infrared "
              "filter and lens cap and exposure and that the LEDs light")


def test_an_arena_whose_search_found_no_brightness_fails_with_its_error_row(tmp_path):
    # Preflight.cs TileCheck: no tile seen even at 255 ends the file with the search's rows and one error row naming the
    # tiles still dim, as the task's tile mapper stops; the record keeps the last brightness tried and the dark level.
    from coen_qc_preflight_rig import led_arena

    check = _raw(tmp_path, GOOD_ARENA)
    blank = dict.fromkeys(led_arena.COLUMNS, "")
    search = blank | {"state": "search", "width": "720", "height": "540", "meanLevel": "112.4", "darkLevel": "112"}
    rows = [search | {"brightness": "10"}] + [search | {"tile": "tile01", "brightness": str(b), "peak": "0"}
                                              for b in (10, 16, 32, 64, 128)]
    rows += [search | {"tile": t, "brightness": "255", "peak": "0"} for t in ("tile01", "tile02")]
    rows += [blank | {"state": "error", "brightness": "255", "darkLevel": "112", "detail": DIM_AT_255}]
    led_arena.path(check, "LedArena-Main").write_text(
        ",".join(led_arena.COLUMNS) + "\n" + "".join(",".join(r[c] for c in led_arena.COLUMNS) + "\n" for r in rows),
        encoding="utf-8")
    record = judge.judge(FIXTURES / "PINK-ACUTE.yml", check, THRESHOLDS, "PINK-ACUTE", "abc")
    assert _arena_why(record) == {"LedArena-Main": DIM_AT_255}
    arena = record["devices"][-1]
    assert (arena["brightness"], arena["threshold"], arena["darkLevel"]) == (255, None, 112)
    json.dumps(record)


def test_pink_acute_s_check_that_counted_from_the_send_still_judges(tmp_path):
    # PINK-ACUTE, 18 Dec 2026 08:50 (this branch before the arena's confirmation was waited for): tile01, the first tile
    # lit after the all-off frame carrying each new brightness, measured 33 ms (5 frames at 150 Hz) after its send, before
    # the brightness packet, its frame and the show were done, so it read dim at every brightness (0, then 112 at 255) while
    # the LED map saw its 16 LEDs peak 176 to 245 at 64.
    check = _raw(tmp_path, GOOD_ARENA)
    led_arena.path(check, "LedArena-Main").write_bytes(
        (FIXTURES / "led-arena-pink-acute-20261218-085047" / "LedArena-Main.csv").read_bytes())
    record = judge.judge(FIXTURES / "PINK-ACUTE.yml", check, THRESHOLDS, "PINK-ACUTE", "abc")
    assert _arena_why(record) == {"LedArena-Main": "at brightness 255 the other tiles showed but tile01 (peak 112) peaked "
                                                   "under 150 (the dark level 110 plus PeakMargin 40): check those tiles' "
                                                   "LEDs and wiring"}
    arena = record["devices"][-1]
    assert (arena["brightness"], arena["threshold"], arena["darkLevel"]) == (255, None, 110)


def test_a_retest_of_the_led_arena_alone_judges_its_tiles_only(tmp_path):
    # A Check of LedArena-Main alone: raw.csv its header only, the tiles' rows its report.
    check = _raw(tmp_path, [])
    _tiles(check)
    record = judge.judge(FIXTURES / "PINK-ACUTE.yml", check, THRESHOLDS, "PINK-ACUTE", "abc", ["LedArena-Main"])
    assert record["passed"] and [d["device"] for d in record["devices"]] == ["LedArena-Main"]


PROJECTED = [("frames", "300"), ("seconds", "5")]
MIC_ROWS = [("Microphone-UltraMic", "buffers", "50", ""), ("Microphone-UltraMic", "seconds", "5", "")]
ULTRAMIC_YML = {"ultraMic": {"deviceName": "Microphone (UltraMic 192K 16 bi", "sampleRate": 192000, "bufferLengthMs": 100}}


def _with_mic(tmp_path, name="GREEN-DOME-1"):
    """The rig's rig.yml with its UltraMic, as the domes' have had since lib-coen-rigs PR #36."""
    data = yaml.safe_load((FIXTURES / f"{name}.yml").read_text(encoding="utf-8"))
    data["microphone"] = ULTRAMIC_YML
    f = tmp_path / "rig.yml"
    f.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return f


def _bursts(heard, latency_ms=60.0, level=3000.0, room=30.0, seconds=None, rate=192000):
    """A synthetic recording of the speakers' slots, as SpeakerRecording writes it: the room's broadband noise (`room`,
    sd in 16-bit steps) throughout, and each speaker heard (`heard`, in rig.yml's order) its BURST_MS tone at the start of
    its slot, `latency_ms` into the recording, with a short decaying tail as a dome's echo."""
    import numpy as np

    from coen_qc_preflight_rig import speakers

    x = np.random.default_rng(1).normal(0, room, int((seconds or speakers.record_seconds(len(heard))) * rate))
    t = np.arange(int(speakers.BURST_MS * rate / 1000)) / rate
    tone = level * np.sin(2 * np.pi * speakers.TONE_HZ * t)
    tail = tone[: int(0.03 * rate)] * np.exp(-np.arange(int(0.03 * rate)) / (0.005 * rate))
    for k, on in enumerate(heard):
        at = int((latency_ms + k * speakers.SLOT_MS) * rate / 1000)
        if on and at < x.size:
            sound = np.concatenate([tone, tail])[: x.size - at]
            x[at:at + sound.size] += sound
    return np.clip(np.round(x), -32768, 32767)


def _dome(tmp_path, projection=PROJECTED, heard=(True, True, True), mic_rows=MIC_ROWS, recording=None, record=False):
    """GREEN-DOME-1 with its UltraMic, every other device reporting well, the mic's burst and its recording of the
    speakers (`recording`, else `_bursts(heard)`; False for none) in the check's folder: the failed devices' whys, or
    the whole record."""
    rows = _boards(DOME[:6]) + \
           [(d, m, v, "") for d in DOME[6:9] for m, v in (("frames", "250"), ("seconds", "5"))] + \
           list(mic_rows) + [("Projector", m, v, "") for m, v in projection]
    raw = _raw(tmp_path, rows)
    _wav(tmp_path, _noise())
    if recording is not False:
        _wav(tmp_path, _bursts(heard) if recording is None else recording, name=judge.speaker_path(raw).name)
    out = judge.judge(_with_mic(tmp_path), raw, THRESHOLDS, "GREEN-DOME-1", "abc")
    return out if record else {d["device"]: d["why"] for d in out["devices"] if not d["ok"]}


def test_the_projector_passes_on_its_frames_and_timing_with_no_person_asked(tmp_path):
    # Pip, 13 Dec 2026: the photodiode seeing the square shows the picture reaches the screen; no person row.
    record = _dome(tmp_path, record=True)
    projector = next(d for d in record["devices"] if d["device"] == "Projector")
    assert projector["ok"] and set(projector["timing"]) == {"display", "bonsai", "photodiode", "light"}
    assert "personConfirms" not in yaml.safe_load(THRESHOLDS.read_text(encoding="utf-8"))["projector"]


def test_a_slow_projector_fails(tmp_path):
    assert _dome(tmp_path, [("frames", "50"), ("seconds", "5")]) == {"Projector": "10.0 frames/s drawn, 55 needed"}


def _speakers_of(record):
    return next(d for d in record["devices"] if d["device"] == "SpeakerArray")


def test_every_speaker_heard_passes_with_no_person_asked(tmp_path):
    # Pip, 13 Dec 2026: the microphone decides. No person row, no sounds rows: the recording is the report.
    record = _dome(tmp_path, record=True)
    assert record["passed"], record
    found = _speakers_of(record)
    assert found["heard"] == 3 and [s["speaker"] for s in found["speakers"]] == ["left", "right", "centre"]
    assert [s["channel"] for s in found["speakers"]] == [0, 1, 2] and all(s["heard"] for s in found["speakers"])
    assert abs(found["offsetMs"] - 60) <= 5 and min(s["aboveFloorDb"] for s in found["speakers"]) > 30


@pytest.mark.parametrize("heard", [(True, True, True), (True, False, False)])
def test_the_record_with_the_speakers_heard_is_written_as_json(tmp_path, heard):
    # BLUE-OPTO-2, 13 Dec 2026: numpy's bool and int64 in the SpeakerArray entry, and no pass record was written.
    record = _dome(tmp_path, heard=heard, record=True)
    assert json.loads(json.dumps(record)) == record


@pytest.mark.parametrize("latency_ms", [0, 30, 170])
def test_the_slots_are_found_wherever_the_first_burst_starts_within_the_latency_allowed(tmp_path, latency_ms):
    found = _speakers_of(_dome(tmp_path, recording=_bursts([True, False, True], latency_ms=latency_ms), record=True))
    assert [s["heard"] for s in found["speakers"]] == [True, False, True]
    assert abs(found["offsetMs"] - latency_ms) <= 5


@pytest.mark.parametrize("heard", [(True, True, True), (False, True, True), (True, False, True)])
def test_a_silent_speaker_at_no_delay_is_never_taken_for_a_slot_late(tmp_path, heard):
    found = _speakers_of(_dome(tmp_path, recording=_bursts(list(heard), latency_ms=0), record=True))
    assert [s["heard"] for s in found["speakers"]] == list(heard) and found["offsetMs"] <= 5


@pytest.mark.parametrize("latency_ms", [250, 300])
def test_a_delay_over_the_latency_allowed_fails_with_its_delay_naming_no_speaker(tmp_path, latency_ms):
    # Review, 13 Dec 2026: searched only to maxLatencyMs (180), 250 ms heard all three silent and 300 ms named the
    # wrong one; the offset is searched over a whole slot, and found past maxLatencyMs is the failure.
    record = _dome(tmp_path, recording=_bursts([True, False, True], latency_ms=latency_ms), record=True)
    found = _speakers_of(record)
    delay = re.fullmatch(r"Sound Delay (\d+) ms, Over 180 ms", found["why"])
    assert not found["ok"] and delay and abs(int(delay[1]) - latency_ms) <= 5
    assert abs(found["offsetMs"] - latency_ms) <= 5 and "speakers" not in found and "silent" not in found["why"]


def test_missing_bursts_fail_naming_each_silent_speaker(tmp_path):
    assert _dome(tmp_path, heard=(True, False, False)) == \
        {"SpeakerArray": "1 of 3 speakers heard; silent: right (channel 1), centre (channel 2)"}
    assert _dome(tmp_path, heard=(False, True, True)) == {"SpeakerArray": "2 of 3 speakers heard; silent: left (channel 0)"}


def test_a_noisy_room_still_hears_each_burst_over_its_own_floor(tmp_path):
    # Broadband noise 20 times the quiet room's is in the floor too: each burst is judged over it.
    found = _speakers_of(_dome(tmp_path, recording=_bursts([True, True, False], room=600), record=True))
    assert [s["heard"] for s in found["speakers"]] == [True, True, False]


def test_a_room_louder_than_the_bursts_hears_none_and_says_how_loud(tmp_path):
    why = _dome(tmp_path, recording=_bursts([True, True, True], level=100, room=3000))["SpeakerArray"]
    assert why.startswith("0 of 3 speakers heard; silent: left (channel 0), right (channel 1), centre (channel 2) (7-9 kHz never 10 dB over the room's ")


def test_digital_silence_hears_none(tmp_path):
    import numpy as np

    why = _dome(tmp_path, recording=np.zeros(12 * 192000))["SpeakerArray"]
    assert why.startswith("0 of 3 speakers heard; silent: left (channel 0)")


def test_no_capture_device_fails_with_its_reason_never_as_silent_speakers(tmp_path):
    # A Remote Desktop session takes the rig's audio: Windows lists no capture device, the UltraMic with it (lib-coen-rigs
    # MicrophoneCapture.FindDevice's words), and nothing was recorded.
    said = ("No capture device on this PC has the name 'Microphone (UltraMic 192K 16 bi'. WASAPI lists no capture "
            "device. Plug the microphone in or set deviceName to its name as listed here.")
    failed = _dome(tmp_path, mic_rows=[("Microphone-UltraMic", "error", "", said)], recording=False)
    assert failed["Microphone-UltraMic"] == said
    assert failed["SpeakerArray"] == f"not heard: Microphone-UltraMic failed: {said}{judge.REMOTE_HINT}"
    assert "silent" not in failed["SpeakerArray"]
    # Another fault of the microphone is said as it is, with no word of Remote Desktop.
    other = _dome(tmp_path, mic_rows=[("Microphone-UltraMic", "error", "", "it sent no report in 10 s")], recording=False)
    assert other["SpeakerArray"] == "not heard: Microphone-UltraMic failed: it sent no report in 10 s"


def test_no_recording_or_a_short_one_fails_saying_so(tmp_path):
    assert _dome(tmp_path / "none", recording=False)["SpeakerArray"] == \
        "the bursts were not recorded: Microphone-UltraMic recorded nothing in the check"
    assert _dome(tmp_path / "short", recording=_bursts([True] * 3, seconds=0.5))["SpeakerArray"] == \
        "the bursts' recording is 0.50 s, 1.20 needed for 3 speakers"


def test_a_side_file_missing_from_the_check_s_folder_fails_its_device(tmp_path):
    # Every file in the folder is the check's own (no age to judge): one the workflow did not write is not recorded.
    from coen_qc_preflight_rig import projector_timing

    check = tmp_path / "check"
    assert _dome(check) == {}
    judge.burst_path(check, "Microphone-UltraMic").unlink()
    judge.speaker_path(check).unlink()
    projector_timing.recording_path(check).unlink()
    failed = {d["device"]: d["why"] for d in judge.judge(_with_mic(tmp_path), check, THRESHOLDS, "GREEN-DOME-1", "abc")["devices"]
              if not d["ok"]}
    assert failed["Microphone-UltraMic"] == "no burst recorded"
    assert failed["SpeakerArray"] == "the bursts were not recorded: Microphone-UltraMic recorded nothing in the check"
    assert failed["Projector"].startswith("Bonsai: the timing was not recorded (ProjectorTiming.csv)")
    assert set(failed) == {"Microphone-UltraMic", "SpeakerArray", "Projector"}


def test_a_rig_with_no_microphone_cannot_hear_its_speakers(tmp_path):
    rows = _boards(DOME[:6]) + \
           [(d, m, v, "") for d in DOME[6:9] for m, v in (("frames", "250"), ("seconds", "5"))] + \
           [("Projector", m, v, "") for m, v in PROJECTED]
    record = judge.judge(FIXTURES / "GREEN-DOME-1.yml", _raw(tmp_path, rows), THRESHOLDS, "GREEN-DOME-1", "abc")
    assert {d["device"]: d["why"] for d in record["devices"] if not d["ok"]} == \
        {"SpeakerArray": "rig.yml has no microphone to hear the speakers with"}


ZAPIT_PFS = FIXTURES / "calibration" / "Zapit-Experiment.pfs"  # BLUE-OPTO-2's: TriggerMode Off, 30.0003 Hz


def _opto(tmp_path, zapit, rig_yml=FIXTURES / "BLUE-OPTO-2.yml"):
    """BLUE-OPTO-2's failed devices but its speakers (heard by a microphone its fixture lacks: their own tests above),
    every other device passing; zapit: Camera-Zapit's (measure, value) rows."""
    rows = _boards(DOME[:6]) + \
           [(d, m, v, "") for d in DOME[6:9] for m, v in (("frames", "250"), ("seconds", "5"))] + \
           [("Camera-Zapit", m, v, "") for m, v in zapit] + \
           [("Projector", m, v, "") for m, v in PROJECTED]
    record = judge.judge(rig_yml, _raw(tmp_path, rows), THRESHOLDS, "BLUE-OPTO-2", "abc")
    return {d["device"]: d["why"] for d in record["devices"] if not d["ok"] and d["device"] != "SpeakerArray"}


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

    check = _raw(tmp_path / "20261106-090000", GOOD_BBOX)
    then = datetime(2026, 11, 6, 9, 0, tzinfo=timezone.utc).timestamp()
    os.utime(judge.raw_path(check), (then, then))
    record = judge.judge(FIXTURES / "BBOX-1.yml", check, THRESHOLDS, "BBOX-1", "abc")
    assert record["at"] == "2026-11-06T09:00:00+00:00"
    assert record["checks"] == ["20261106-090000"], "the record names the check it was judged from"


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


# The microphone (lib-coen-rigs PR #36's Microphone-UltraMic): judged on its own until the lib pin includes it in plan().
ULTRAMIC = plan.Planned("microphone", "ultraMic",
                        Microphone(deviceName="Microphone (UltraMic 192K 16 bi", sampleRate=192000, bufferLengthMs=100))
MIC_LIMITS = yaml.safe_load(THRESHOLDS.read_text(encoding="utf-8"))["microphone"]
BUFFERS = {"buffers": ("50", ""), "seconds": ("5", "")}  # 10 a second, as bufferLengthMs 100 gives


def _mic(folder, burst=None, measures=BUFFERS):
    """The verdict on burst, copied in as the check folder's Microphone-UltraMic.wav."""
    import shutil

    wav = judge.burst_path(folder, "Microphone-UltraMic")
    if burst is not None and burst != wav:
        shutil.copy(burst, wav)
    judge.raw_path(folder).write_text("device,measure,value,detail\n", encoding="utf-8")
    return judge.device_verdict(ULTRAMIC, measures, MIC_LIMITS, None, folder)


def _wav(folder, samples, rate=192000, channels=1, name="Microphone-UltraMic.wav"):
    import wave

    import numpy as np

    f = folder / name
    with wave.open(str(f), "wb") as w:
        w.setnchannels(channels), w.setsampwidth(2), w.setframerate(rate)
        w.writeframes(np.asarray(samples, "<i2").tobytes())
    return f


def _noise(seconds=2.0):
    import numpy as np

    return np.random.default_rng(0).normal(0, 300, int(seconds * 192000))  # white to 96 kHz, well above the floor


def test_each_file_has_its_fixed_name_in_the_check_s_folder():
    from coen_qc_preflight_rig import projector_timing

    check = Path("C:/x/preflight/checks/20261214-193005")
    assert judge.raw_path(check) == check / "raw.csv"
    assert judge.burst_path(check, "Microphone-UltraMic") == check / "Microphone-UltraMic.wav"
    assert judge.speaker_path(check) == check / "SpeakerArray.wav"
    assert projector_timing.recording_path(check) == check / "ProjectorTiming.csv"
    assert projector_timing.display_path(check) == check / "Display.json"
    from coen_qc_preflight_rig import led_arena

    assert led_arena.path(check, "LedArena-Main") == check / "LedArena-Main.csv"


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
    assert _mic(tmp_path, good, {"buffers": ("50", ""), "seconds": ("5.058", "")}) == ""  # the lowest healthy check, 9.89
    assert _mic(tmp_path, good, {"buffers": ("48", ""), "seconds": ("5", "")}) == ""
    assert _mic(tmp_path, good, {"buffers": ("47", ""), "seconds": ("5", "")}) == "9.4 buffers/s, 9.5 needed"
    assert _mic(tmp_path, good, {"error": ("", "in use")}) == "in use"


def test_a_missing_burst_or_the_wrong_channels_fail(tmp_path):
    import numpy as np

    assert _mic(tmp_path) == "no burst recorded"
    stereo = _wav(tmp_path, np.zeros(4 * 192000), channels=2)
    assert _mic(tmp_path, stereo) == "recorded 2 channel, 16 bit; 1 channel, 16 bit needed"


def test_a_24_bit_or_float_burst_fails_as_its_format_not_as_short(tmp_path):
    import struct
    import wave

    wav = judge.burst_path(tmp_path, "Microphone-UltraMic")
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


def test_the_floor_is_rounding_noise():
    import numpy as np

    from coen_qc_preflight_rig import microphone

    # Uniform rounding error (variance 1/12) measures at the analytic floor, within a few tenths of a dB.
    x = np.random.default_rng(1).uniform(-0.5, 0.5, 4 * 192000)
    b = microphone.Burst(192000, 1, 16, x)
    assert abs(microphone.band_db(b) - microphone.floor_db()) < 0.3
    assert abs(microphone.level_db(b)) < 0.1


def _dome_run(folder, rows=None):
    """A full dome check's folder (GREEN-DOME-1 with its UltraMic): raw.csv, the mic's burst, the speakers' recording and
    the projector's timing; and the rig.yml beside it."""
    rows = rows if rows is not None else _boards(DOME[:6]) + \
        [(d, m, v, "") for d in DOME[6:9] for m, v in (("frames", "250"), ("seconds", "5"))] + \
        MIC_ROWS + [("Projector", m, v, "") for m, v in PROJECTED]
    check = _raw(folder, rows)
    _wav(check, _noise())
    _wav(check, _bursts((True, True, True)), name=judge.speaker_path(check).name)
    return _with_mic(folder.parent), check


def _cli(rig_yml, check, out, *extra):
    from coen_qc_preflight_rig import cli

    return cli.main(["judge", str(rig_yml), str(check), str(out), "--rig", "GREEN-DOME-1", "--commit", "abc",
                     "--thresholds", str(THRESHOLDS), *extra])


def test_the_judge_draws_each_recorded_device_into_the_check_s_folder(tmp_path):
    out = tmp_path / "preflight" / "last.json"
    rig_yml, check = _dome_run(out.parent / "checks" / "20261214-193005")
    assert _cli(rig_yml, check, out) == 0
    record = json.loads(out.read_text(encoding="utf-8"))
    assert record["checks"] == ["20261214-193005"]
    plots = {d["device"]: d.get("plot") for d in record["devices"] if d.get("plot")}
    assert plots == {name: f"checks/20261214-193005/{name}.png" for name in ("Microphone-UltraMic", "SpeakerArray", "Projector")}
    assert all((out.parent / p).stat().st_size > 10_000 for p in plots.values())


def test_a_full_check_writes_its_own_verdict_into_its_folder(tmp_path):
    out = tmp_path / "preflight" / "last.json"
    rig_yml, check = _dome_run(out.parent / "checks" / "20261214-193005")
    assert _cli(rig_yml, check, out) == 0
    assert json.loads(judge.record_path(check).read_text(encoding="utf-8")) == json.loads(out.read_text(encoding="utf-8"))


def test_a_disk_that_refuses_the_check_s_own_files_still_gives_the_verdict(tmp_path, monkeypatch, capsys):
    from coen_qc_preflight_rig import reduced

    def refused(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(reduced, "write_all", refused)
    out = tmp_path / "preflight" / "last.json"
    rig_yml, check = _dome_run(out.parent / "checks" / "20261214-193005")
    assert _cli(rig_yml, check, out) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["checks"] == ["20261214-193005"]
    assert "disk full" in capsys.readouterr().err


def test_a_retest_writes_its_fresh_verdict_before_the_merge(tmp_path):
    out = tmp_path / "preflight" / "last.json"
    checks = out.parent / "checks"
    rig_yml, full_check = _dome_run(checks / "20261214-193005")
    assert _cli(rig_yml, full_check, out) == 0
    full_own = judge.record_path(full_check).read_text(encoding="utf-8")
    _, again = _dome_run(checks / "20261214-193100", [("Projector", "frames", "50", ""), ("Projector", "seconds", "5", "")])
    assert _cli(rig_yml, again, out, "--only", "Projector", "--previous", str(out)) == 1
    own = json.loads(judge.record_path(again).read_text(encoding="utf-8"))
    assert own["checks"] == ["20261214-193100"] and not own["passed"] and "retested" not in own
    assert [d["device"] for d in own["devices"]] == ["Projector"], "this check's devices alone"
    assert judge.record_path(full_check).read_text(encoding="utf-8") == full_own, "the full check's own verdict stands"


def test_a_folder_without_raw_csv_is_not_judged(tmp_path, capsys):
    out = tmp_path / "preflight" / "last.json"
    rig_yml, check = _dome_run(out.parent / "checks" / "20261214-193005")
    judge.raw_path(check).unlink()
    assert _cli(rig_yml, check, out) == 3
    assert "no raw.csv in" in capsys.readouterr().err and not out.exists()


def test_a_retest_replaces_only_its_devices_and_keeps_the_full_check_s_window(tmp_path):
    out = tmp_path / "preflight" / "last.json"
    checks = out.parent / "checks"
    rig_yml, full_check = _dome_run(checks / "20261214-193005")
    assert _cli(rig_yml, full_check, out) == 0
    full = json.loads(out.read_text(encoding="utf-8"))
    # the retest: only the projector, which now fails
    _, again = _dome_run(checks / "20261214-193100", [("Projector", "frames", "50", ""), ("Projector", "seconds", "5", "")])
    assert _cli(rig_yml, again, out, "--only", "Projector", "--previous", str(out)) == 1
    merged = json.loads(out.read_text(encoding="utf-8"))
    assert (merged["at"], merged["rigYmlSha256"], merged["checkCommit"]) == (full["at"], full["rigYmlSha256"], "abc")
    assert merged["retested"] == ["Projector"] and not merged["passed"]
    assert merged["checks"] == ["20261214-193005", "20261214-193100"]
    projector = next(d for d in merged["devices"] if d["device"] == "Projector")
    assert projector["why"].startswith("10.0 frames/s drawn") and "retestedAt" in projector
    assert projector["plot"] == "checks/20261214-193100/Projector.png" and (out.parent / projector["plot"]).is_file()
    assert [d for d in merged["devices"] if d["device"] != "Projector"] == \
        [d for d in full["devices"] if d["device"] != "Projector"], "the others stand as the full check left them, plots too"
    # a second retest, the projector passing again: the names accumulate, the record passes
    _, third = _dome_run(checks / "20261214-193200", [("Projector", m, v, "") for m, v in PROJECTED])
    assert _cli(rig_yml, third, out, "--only", "Projector,SpeakerArray", "--previous", str(out)) == 0
    record = json.loads(out.read_text(encoding="utf-8"))
    assert record["passed"] and record["retested"] == ["Projector", "SpeakerArray"] and record["at"] == full["at"]
    assert record["checks"] == ["20261214-193005", "20261214-193100", "20261214-193200"]


@pytest.mark.parametrize("spoil, reason", [
    (None, "there is no earlier record"),
    (lambda r: "not json", "the earlier record does not read"),
    (lambda r: json.dumps({k: v for k, v in r.items() if k != "checks"}), "the earlier record names no check it was judged from"),
    (lambda r: json.dumps({**r, "rigYmlSha256": "0"}), "rig.yml has changed since the last full check"),
    (lambda r: json.dumps({**r, "checkCommit": "def"}), "the check has changed since the last full check"),
])
def test_a_retest_without_a_record_it_can_stand_on_is_refused(tmp_path, capsys, spoil, reason):
    rig_yml, check = _dome_run(tmp_path / "checks" / "20261214-193005")
    previous = tmp_path / "last.json"
    assert _cli(rig_yml, check, previous) == 0
    if spoil is None:
        previous.unlink()
    else:
        previous.write_text(spoil(json.loads(previous.read_text(encoding="utf-8"))), encoding="utf-8")
    out = tmp_path / "out" / "last.json"
    capsys.readouterr()
    assert _cli(rig_yml, check, out, "--only", "Projector", "--previous", str(previous)) == 2
    assert capsys.readouterr().err.startswith(f"a full Preflight Check is needed: {reason}")
    assert not out.parent.exists(), "nothing written"
    assert json.loads(judge.record_path(check).read_text(encoding="utf-8"))["checks"] == ["20261214-193005"], \
        "the refused retest leaves the check's own verdict as its full judgement wrote it"


# The reduced recordings (plan v9 Stage H): kept for every check, so the judge's measures can be run again on them.


def test_the_judge_writes_the_reduced_recordings_16_bit_mono(tmp_path):
    from coen_qc_preflight_rig import microphone, reduced

    out = tmp_path / "preflight" / "last.json"
    rig_yml, check = _dome_run(out.parent / "checks" / "20261214-193005")
    assert _cli(rig_yml, check, out) == 0
    speakers, mic = check / "SpeakerArray-24k.wav", check / "Microphone-UltraMic-96k.wav"
    assert (reduced.speakers_path(check), reduced.microphone_path(check, "Microphone-UltraMic")) == (speakers, mic)
    s, m = microphone.read(speakers), microphone.read(mic)
    assert (s.rate, s.channels, s.bits, m.rate, m.channels, m.bits) == (24000, 1, 16, 96000, 1, 16)
    full = microphone.read(judge.speaker_path(check))
    burst = microphone.read(judge.burst_path(check, "Microphone-UltraMic"))
    assert abs(s.samples.size - full.samples.size / 8) <= 1 and abs(m.samples.size - burst.samples.size / 2) <= 1, \
        "the whole burst, at half the rate"
    assert speakers.stat().st_size + mic.stat().st_size < 1e6


def test_a_retest_without_the_recordings_writes_no_reduced_copy(tmp_path):
    out = tmp_path / "preflight" / "last.json"
    checks = out.parent / "checks"
    rig_yml, full = _dome_run(checks / "20261214-193005")
    assert _cli(rig_yml, full, out) == 0
    again = _raw(checks / "20261214-193100", [("Projector", m, v, "") for m, v in PROJECTED])
    assert _cli(rig_yml, again, out, "--only", "Projector", "--previous", str(out)) == 0
    assert not list(again.glob("*-*k.wav"))


@pytest.mark.parametrize("heard, latency_ms", [((True, True, True), 60), ((True, False, True), 170), ((False, True, True), 0),
                                               ((True, False, False), 250)])
def test_the_speaker_verdict_on_the_24_khz_copy_is_the_full_one_s(tmp_path, heard, latency_ms):
    import shutil

    from coen_qc_preflight_rig import reduced

    full_check, small_check = tmp_path / "full", tmp_path / "small"
    full_check.mkdir(), small_check.mkdir()
    rig_yml = _with_mic(tmp_path)
    _wav(full_check, _bursts(heard, latency_ms=latency_ms), name="SpeakerArray.wav")
    reduced.write_all(full_check, judge.speaker_path(full_check), {})
    shutil.copy(reduced.speakers_path(full_check), judge.speaker_path(small_check))
    planned = plan.plan(rig.load(rig_yml))
    device = next(d for d in planned if d.kind == "speakerArray")
    limits = yaml.safe_load(THRESHOLDS.read_text(encoding="utf-8"))["speakerArray"]
    full_why, full_found = judge.speaker_verdict(device, planned, {}, limits, full_check)
    small_why, small_found = judge.speaker_verdict(device, planned, {}, limits, small_check)
    assert small_why == full_why or re.sub(r"\d+", "N", small_why) == re.sub(r"\d+", "N", full_why)
    assert [s["heard"] for s in small_found.get("speakers", [])] == [s["heard"] for s in full_found.get("speakers", [])]
    assert abs(small_found["offsetMs"] - full_found["offsetMs"]) <= 5
    heard_db = [(a["aboveFloorDb"], b["aboveFloorDb"]) for a, b in zip(full_found.get("speakers", []), small_found.get("speakers", []))
                if a["heard"]]
    assert all(abs(a - b) <= 1.5 for a, b in heard_db), heard_db


@pytest.mark.parametrize("fixture, passes", [("microphone-exclusive.wav", True), ("microphone-openal.wav", False)])
def test_the_ultrasound_survives_at_96_khz(tmp_path, fixture, passes):
    # 24-40 kHz is under the 96 kHz copy's 48 kHz Nyquist: its level is the full burst's less the 3 dB a broadband
    # sound loses per bin at half the rate (the same density over half the bandwidth), and the shared path's
    # nothing-above-24-kHz still reads as nothing.
    import shutil

    from coen_qc_preflight_rig import microphone, reduced

    burst = judge.burst_path(tmp_path, "Microphone-UltraMic")
    shutil.copy(FIXTURES / fixture, burst)
    (small,) = reduced.write_all(tmp_path, tmp_path / "none.wav", {"Microphone-UltraMic": burst})
    full, reduced_burst = microphone.read(burst), microphone.read(small)
    first = microphone.Burst(full.rate, 1, 16, full.samples[: full.rate])
    above = microphone.band_db(reduced_burst) - microphone.floor_db()
    expected = microphone.band_db(first) - 10 * np.log10(full.rate / reduced.MICROPHONE_RATE) - microphone.floor_db()
    if passes:
        assert abs(above - expected) < 1.0, (above, expected)
        assert above >= MIC_LIMITS["minUltrasoundDb"]
    else:
        assert above < MIC_LIMITS["minUltrasoundDb"]


def test_the_resampler_keeps_a_tone_in_band_and_removes_one_above_the_new_nyquist():
    from coen_qc_preflight_rig import reduced

    t = np.arange(192000) / 192000
    for hz, kept in ((8000, True), (30000, False)):
        y = reduced.resample(1000 * np.sin(2 * np.pi * hz * t), 192000, 24000)
        assert y.size == 24000
        rms = np.sqrt(np.mean(y[500:-500] ** 2))
        assert (abs(rms - 1000 / np.sqrt(2)) < 10) if kept else rms < 1, (hz, rms)
    z = reduced.resample(np.sin(2 * np.pi * 8000 * np.arange(250000) / 250000), 250000, 24000)
    assert z.size == 24000 and abs(np.sqrt(np.mean(z[500:-500] ** 2)) - 1 / np.sqrt(2)) < 0.01
