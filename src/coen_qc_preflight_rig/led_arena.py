"""Whether every tile of the LED arena lit, as its camera saw it (16 Dec 2026: no person asked, the overhead camera decides,
failures named).

At each check of LedArena-Main, LedArenaTiles in src\\arena.bonsai (Preflight.cs CheckTiles) first runs the task's own
search (coen-arena-localization TileMapper.cs TileMapping; the two must move together): every tile off, its dark level D,
then each rig.yml tile lit alone at rig.yml's ledArena brightness, the tiles started again at the next of 1, 2, 4 ... 128,
255 above it at the first tile that does not peak 40 grey levels above D, until every tile does; the threshold T is halfway
between D and the dimmest tile's peak (at most 254). Then it sends every tile off and each tile white and off again in
rig.yml's order at that brightness, as the task's tile mapper does, and measures each state on the
tileMapping.settleFrames-th camera frame from the first after the arena said it showed it (its Arduino's Bitmask shown
line naming the frame sent, its number shownFrame; shownHarpTime that frame's; a check of 18 to 19 Dec 2026 that took
any such line, UNPAIRED_COLUMNS, and one of 18 Dec 2026 before that, UNCONFIRMED_COLUMNS, counted from the send, are
still judged): one row each of the check's `<device>.csv` (COLUMNS, Preflight.cs
TileCheck.Header), `search` rows first, then `off` or `lit` (with its tile, each with the brightness, T, D and the tile's
peak), then a `zone` row a tile, or an `error` row saying why nothing more was measured (no brightness up to 255 showed
every tile: the tiles still dim named). Pixels are counted above T, a lit tile's leaving out those already above it on the
off frame before, as the task's tile mapper takes them; rig.yml's tileMapping.threshold is not read. A check written before
18 Dec 2026 (OLD_COLUMNS: no search, pixels above tileMapping.threshold) is still judged. Judged against thresholds.yml's
ledArena, by the task's own rules (coen-arena-localization TileMapper.cs; the two must move together): every tile
lit (minLitPixels), no more than maxSharedLitFraction of a tile's pixels lit by an earlier tile (the task's
MaxSharedLitFraction), no tile's zone under minZoneMedianFraction of the median tile's (MinZoneMedianFraction), and two
tiles' centroids apart (minSeparationPixels). Light with every tile off is recorded (offPixels), never failed: the task
leaves it out. Each tile is also seen in its own rig.yml place (maxPlaceErrorCm, `places`), so two tiles swapped in the
wiring or in rig.yml, a tile in the wrong place or a row shifted fail, though each lights alone; and the arena the right
way round (maxRotationDeg, `way_round`), so a layout transposed, mirrored, turned round or a quarter turn against the
camera fails, though every tile is where its neighbours put it.

The floor's cm are as the overhead camera sees it (the lab's convention, app-rig-control led_map.py): xCm grows to the
right and yCm down the image, tile01 (5, 5) top left, however the camera is mounted: rig.yml's tiles are numbered as the
camera sees them.
"""

import csv
import math
from pathlib import Path

import numpy as np
from coen_rigs.devices.led_arena_fit import apply, fit_places

COLUMNS = ("state", "tile", "sentHarpTime", "shownHarpTime", "shownFrame", "frameHarpTime", "frameId", "width", "height",
           "meanLevel", "pixelsAbove", "centroidX", "centroidY", "left", "top", "right", "bottom", "overlapPixels",
           "overlapTile", "zonePixels", "brightness", "threshold", "darkLevel", "peak", "detail")
# A check's file of 18 to 19 Dec 2026 that took any Bitmask shown line after the send as the send's, its frame unrecorded.
UNPAIRED_COLUMNS = tuple(c for c in COLUMNS if c != "shownFrame")
# A check's file of 18 Dec 2026 before the arena's confirmation was waited for: settleFrames counted from the send.
UNCONFIRMED_COLUMNS = tuple(c for c in UNPAIRED_COLUMNS if c != "shownHarpTime")
# A check's file before 18 Dec 2026, its pixels counted above rig.yml's tileMapping.threshold, with no search.
OLD_COLUMNS = tuple(c for c in UNCONFIRMED_COLUMNS if c not in ("brightness", "threshold", "darkLevel", "peak"))


def path(check: Path, device: str) -> Path:
    """Where the workflow writes the tiles' rows: the check's `<device>.csv`, LedArena-Main.csv."""
    return Path(check) / f"{device}.csv"


def read(file: Path) -> list[dict]:
    """The rows as written (COLUMNS, or an older check's UNPAIRED_COLUMNS, UNCONFIRMED_COLUMNS or OLD_COLUMNS); raises
    ValueError for a file that is not the tile check's, OSError for none."""
    with open(file, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        if tuple(reader.fieldnames or ()) not in (COLUMNS, UNPAIRED_COLUMNS, UNCONFIRMED_COLUMNS, OLD_COLUMNS):
            raise ValueError(f"its header is {','.join(reader.fieldnames or ())}, not the tile check's")
        return list(reader)


def _number(row: dict, key: str) -> float | None:
    try:
        value = float(row.get(key) or "nan")
    except ValueError:
        return None
    return None if math.isnan(value) else value


MAX_NAMED = 4  # more tiles off their place than this: a row or column wrong, where the fit may blame the right ones
MIN_FIT_TILES = 5  # an affine map has 3 unknowns an axis, so 3 tiles fit exactly; 5 leave 4 after one is dropped, still one over


def places(seen: dict[str, tuple[float, float]], centres: dict[str, tuple[float, float]], limit: float) -> tuple[dict, list[str], dict]:
    """Each lit tile's place error in cm, the problems naming tiles off their place, and the camera's view the fit found
    (`view`), {} with no fit. seen: each lit tile's centroid in pixels; centres: every rig.yml tile's (xCm, yCm). The
    camera's pixels are fitted to rig.yml's cm over an affine map (any scale, rotation, mirror or tilt of the camera) by
    lib-coen-rigs' coen_rigs.devices.led_arena_fit.fit_places, the fit app-rig-control's LED map also calls (decided 19 Dec
    2026: one shared fit). It starts from the most tiles one map through three of them places within half `limit`, with
    every tile the fit of those places within `limit` taken back, so a wrong tile cannot bend the start however much
    leverage it has; then a kept tile's error is its distance from where the other kept tiles put it, and while the worst
    is over `limit` that tile is dropped and the rest refitted, keeping more than half the tiles; a tile not kept is judged
    by the fit of those kept. A kept tile the others cannot judge (they lie on one line without it) has no error (None)
    and is not named. When the dropping stops at half the tiles with a kept tile still off, no fit was found and the check
    fails whole, naming no tile, as nothing then says which tiles are right. Tiles fitted on or near one line, in rig.yml
    or as the camera saw them, fix no fit: no errors, a problem saying the places cannot be checked, and no view."""
    names = [t for t in centres if t in seen]
    at: dict[tuple[float, float], list[str]] = {}
    for tile, centre in centres.items():
        at.setdefault(centre, []).append(tile)
    if shared := [ts for ts in at.values() if len(ts) > 1]:
        return {}, [f"rig.yml puts {' and '.join(ts)} at one centre ({centres[ts[0]][0]:g}, {centres[ts[0]][1]:g} cm)"
                    for ts in shared], {}
    if np.linalg.matrix_rank(np.array(list(centres.values())) - np.mean(list(centres.values()), axis=0)) < 2:
        return {}, ["rig.yml's tile centres (xCm, yCm) lie on one line: the tiles' places cannot be checked"], {}
    if len(names) < MIN_FIT_TILES:
        return {}, [f"{len(names)} tiles lit with a centroid: {MIN_FIT_TILES} are needed to check their places against rig.yml's"], {}
    source = np.array([seen[t] for t in names], float)
    cm = np.array([centres[t] for t in names], float)
    try:
        h, _, error, over = fit_places(source, cm, limit, "affine")
    except ValueError:  # the lit tiles fitted lie on or near one line, in rig.yml or as the camera saw them
        return {}, [f"the {len(names)} lit tiles fitted lie on one line, in rig.yml or as the camera saw them: their "
                    "places and the camera's view cannot be checked"], {}
    fit = h[:2].T  # pixels (with a 1 after them) to rig.yml's cm, 3 x 2
    put = apply(h, source)  # where the fit puts each tile's centroid, in rig.yml's cm
    errors = {t: None if math.isnan(e) else round(float(e), 2) for t, e in zip(names, error)}
    if over:
        return errors, [f"no fit of the camera's view was found that places over half the tiles within maxPlaceErrorCm "
                        f"({limit:g} cm) of their rig.yml places: check the layout row by row"], {}
    bad = [i for i in range(len(names)) if error[i] > limit]
    if len(bad) > MAX_NAMED:
        return errors, [f"{len(bad)} tiles are not where rig.yml puts them, starting with "
                        f"{', '.join(names[i] for i in bad[:MAX_NAMED])}; with this many wrong the names may be the wrong "
                        "ones: check the layout row by row"], view(fit)
    problems = []
    partner = {}  # two tiles each seen at the other's place
    for i in bad:
        for j in bad:
            if i < j and i not in partner and j not in partner and np.linalg.norm(put[i] - cm[j]) <= limit \
                    and np.linalg.norm(put[j] - cm[i]) <= limit:
                partner[i], partner[j] = j, i
    for i in bad:
        if i not in partner:
            problems.append(f"{names[i]} seen {error[i]:.1f} cm from its place")
        elif i < partner[i]:
            problems.append(f"{names[i]} and {names[partner[i]]} look swapped")
    return errors, problems, view(fit)


def view(fit) -> dict:
    """The camera's view of the floor by a fit of `places` (pixels to rig.yml's cm), for a person to read, as app-rig-control's
    led_map.py reads its fit (the two must agree). The floor's cm are as the overhead camera sees it: xCm grows to the right
    and yCm down the image, tile01 top left, so an upright camera reads 0 and not mirrored. cameraRotationDeg: the way the
    floor's +x points in the image as shown, atan2(-y, x) of it with the image's y down, in degrees counterclockwise on
    screen from the image's rightward (180 a camera turned round). mirrored: the floor seen as in a mirror, the fit's
    determinant negative, as image y and yCm both point down. As rig.yml's tiles are numbered as the camera sees the
    floor, a right rig.yml reads near 0 and not mirrored however the camera is mounted; `way_round` says any other."""
    axes = np.linalg.inv(fit[:2].T)  # pixels a cm along the floor's x (column 0) and y (column 1); the image's y is down
    turn = round(math.degrees(math.atan2(-axes[1, 0], axes[0, 0])), 1) + 0.0  # -0.0 read as 0.0
    return {"cameraRotationDeg": turn if turn > -180 else 180.0, "mirrored": bool(np.linalg.det(axes) < 0)}


def _near(angle: float, to: float, limit: float) -> bool:
    return abs((angle - to + 180) % 360 - 180) <= limit


def _runs(angle: float) -> str:
    """Where a direction at `angle` (degrees counterclockwise on screen from the image's rightward) runs in the image."""
    return min(((0, "across to the right"), (90, "up the image"), (180, "across to the left"), (-90, "down the image")),
               key=lambda q: abs((angle - q[0] + 180) % 360 - 180))[1]


def way_round(centres: dict[str, tuple[float, float]], seen_as: dict, limit: float) -> str:
    """The problem with a view (`view`) mirrored or turned more than `limit` degrees (thresholds.yml's maxRotationDeg)
    from 0, "" for none or no view: the lab numbers rig.yml's tiles as the overhead camera sees the floor (tile01 top
    left, xCm to the right, yCm down the image), so a right rig.yml fits unmirrored and within the limit of 0 however the
    camera is mounted, and any other view means rig.yml's tiles, or the strip's wiring, disagree with the camera. In
    app-rig-control's led_map.way_round words and cases (the two must agree; the task's ArenaCoordinates.Problem refuses
    the same): transposed (mirrored, near -90), transposed across the other diagonal (mirrored, near 90), mirrored top to
    bottom (near 0) or left to right (near 180), turned round (near 180), a quarter turn either way, else the turn itself;
    near a quarter, with where rig.yml's first row and column run in the image. centres: every rig.yml tile's (xCm, yCm)."""
    if not seen_as or seen_as.get("cameraRotationDeg") is None:
        return ""
    turn, mirrored = float(seen_as["cameraRotationDeg"]) + 0.0, bool(seen_as.get("mirrored"))
    if not mirrored and _near(turn, 0, limit):
        return ""
    if mirrored:
        what = ("transposed" if _near(turn, -90, limit)
                else "transposed across the other diagonal" if _near(turn, 90, limit)
                else "mirrored top to bottom" if _near(turn, 0, limit)
                else "mirrored left to right" if _near(turn, 180, limit)
                else f"mirrored and turned {turn:.0f} degrees")
    else:
        what = ("turned round (180 degrees)" if _near(turn, 180, limit) else "turned a quarter turn counterclockwise"
                if _near(turn, 90, limit) else "turned a quarter turn clockwise" if _near(turn, -90, limit)
                else f"turned {turn:.0f} degrees")
    # The floor's +y runs a quarter turn clockwise on screen from its +x, or counterclockwise when mirrored.
    down = turn + 90 if mirrored else turn - 90
    seen = ""
    if centres and any(_near(turn, q, limit) for q in (0, 90, 180, -90)):
        top, left = min(y for _, y in centres.values()), min(x for x, _ in centres.values())
        row = sorted((t for t, (x, y) in centres.items() if abs(y - top) < 1e-6), key=lambda t: centres[t][0])
        column = sorted((t for t, (x, y) in centres.items() if abs(x - left) < 1e-6), key=lambda t: centres[t][1])
        said = []
        if len(row) > 1:
            said.append(f"rig.yml's first row, {row[0]} to {row[-1]}, runs {_runs(turn)}"
                        + ("" if _near(turn, 0, limit) else ", not across to the right"))
        if len(column) > 1:
            said.append(f"its first column, {column[0]} to {column[-1]}, runs {_runs(down)}"
                        + ("" if _near(down, -90, limit) else ", not down the image"))
        seen = ", and ".join(said) + ": " if said else ""
    return (f"{seen}rig.yml's tiles are {what} against the camera (the fit {'mirrored, ' if mirrored else ''}turned "
            f"{turn:.0f} degrees, not within maxRotationDeg ({limit:g}) of 0); renumber rig.yml's tiles as the camera "
            "sees the floor, tile01 top left, left to right, row by row (or fix the strip's wiring to match)")


def levels(rows: list[dict]) -> dict:
    """The brightness, threshold and dark level the check used: the pass's (its `off` and `lit` rows'), else, for a search
    that stopped, the last search or error row's brightness and dark level with no threshold; each None when not recorded
    (a check before 18 Dec 2026)."""
    found = dict.fromkeys(("brightness", "threshold", "darkLevel"))
    measured = [r for r in rows if r.get("state") in ("off", "lit")] or \
               [r for r in rows if r.get("state") in ("search", "error") and _number(r, "brightness") is not None][-1:]
    for row in measured[:1]:
        for key in found:
            value = _number(row, key)
            found[key] = None if value is None else int(value)
    return found


def verdict(device, limits: dict, check: Path, raw: dict | None = None) -> tuple[str, dict]:
    """("", what was seen) when every rig.yml tile lit, alone and in its own place, else why not, naming each tile that
    failed. device: the plan's LedArena entry (its settings the rig.yml entry); raw: its raw.csv measures, where the lib
    writes an error row for a part that did not finish. What was seen: `brightness`, `threshold` and `darkLevel`, those the
    check found and measured at (`levels`; also given with a check's error rows when its search recorded them), `lit`, the
    count, `offPixels`, the most pixels above the threshold with every tile off (recorded, never failed),
    `cameraRotationDeg` and `mirrored` (`view`, None with no fit), and `tiles`, each {tile, lit, pixelsAbove, peak,
    centroidX, centroidY, overlapPixels, overlapTile, zonePixels, placeErrorCm} in rig.yml's order, peak the tile's search
    peak at the brightness found (None in an older check), placeErrorCm (`places`) None for a tile not placed."""
    if raw and "error" in raw:
        return raw["error"][1] or raw["error"][0] or "failed", {}
    tiles = list(device.settings.tiles)
    file = path(check, device.name)
    if not file.is_file():
        return f"the tiles were not measured: no {file.name} in the check", {}
    try:
        rows = read(file)
    except (OSError, ValueError) as error:
        return f"{file.name} does not read: {error}", {}
    used = levels(rows)
    if errors := [r.get("detail") or "failed" for r in rows if r.get("state") == "error"]:
        return "; ".join(errors), used if any(v is not None for v in used.values()) else {}
    if not tiles:
        return f"rig.yml's ledArena {device.instance} has no tiles to light", {}
    offs = [int(_number(r, "pixelsAbove") or 0) for r in rows if r.get("state") == "off"]  # each off frame's pixels
    lit = {r["tile"]: r for r in rows if r.get("state") == "lit"}
    zones = {r["tile"]: int(_number(r, "zonePixels") or 0) for r in rows if r.get("state") == "zone"}
    each = []
    for tile in tiles:
        row = lit.get(tile) or {}
        pixels = int(_number(row, "pixelsAbove") or 0)
        peak = _number(row, "peak")
        each.append({"tile": tile, "lit": bool(row) and pixels >= limits["minLitPixels"], "pixelsAbove": pixels,
                     "peak": None if peak is None else int(peak), "centroidX": _number(row, "centroidX"), "centroidY": _number(row, "centroidY"),
                     "overlapPixels": int(_number(row, "overlapPixels") or 0), "overlapTile": row.get("overlapTile") or "",
                     "zonePixels": zones.get(tile, 0)})
    seen = {t["tile"]: (t["centroidX"], t["centroidY"]) for t in each
            if t["lit"] and t["centroidX"] is not None and t["centroidY"] is not None}
    centres = {name: (tile.x_cm, tile.y_cm) for name, tile in device.settings.tiles.items()}
    errors, misplaced, seen_as = places(seen, centres, limits["maxPlaceErrorCm"])
    for t in each:
        t["placeErrorCm"] = errors.get(t["tile"])
    found = {**used, "lit": sum(t["lit"] for t in each), "offPixels": max(offs, default=0),
             "cameraRotationDeg": seen_as.get("cameraRotationDeg"), "mirrored": seen_as.get("mirrored"), "tiles": each}
    problems = []
    if dark := [t["tile"] for t in each if not t["lit"]]:
        if used["threshold"] is not None:
            above = f"the check's threshold {used['threshold']} (at brightness {used['brightness']})"
        else:  # a check before 18 Dec 2026 counted above rig.yml's fixed threshold
            above = f"rig.yml's tileMapping.threshold {device.settings.tile_mapping.threshold}, as this older check counted"
        problems.append(f"{found['lit']} of {len(tiles)} tiles lit; dark: {', '.join(dark)} "
                        f"(fewer than {limits['minLitPixels']} pixels above {above})")
    if not offs:
        problems.append("no frame was measured with every tile off")
    if not zones:
        problems.append("no tile's zone was measured")
    # The task's rules (coen-arena-localization TileMapper.cs TileMapping.Map and SmallZones), the same numbers in thresholds.yml.
    share = limits["maxSharedLitFraction"]
    shared = [f"{t['tile']} lights {t['overlapPixels']} of its {t['pixelsAbove']} pixels {t['overlapTile']} lit, over the "
              f"{share:.0%} a shared border may" for t in each if t["lit"] and t["overlapPixels"] > share * t["pixelsAbove"]]
    if zones:
        median = float(np.median([t["zonePixels"] for t in each]))
        if small := [t for t in each if t["lit"] and t["zonePixels"] < limits["minZoneMedianFraction"] * median]:
            names = ", ".join(f"{t['tile']} ({t['zonePixels']} zone pixels)" for t in small)
            shared.append(f"{names} under {limits['minZoneMedianFraction']:.0%} of the median tile's zone ({median:g} "
                          "pixels): light with every tile off across a tile's edge, or the tile dim or partly hidden")
    placed = [t for t in each if t["lit"] and t["centroidX"] is not None and t["centroidY"] is not None]
    close = [f"{a['tile']} and {b['tile']} at one place ({d:.1f} pixels apart)" for i, a in enumerate(placed) for b in placed[i + 1:]
             if (d := math.dist((a["centroidX"], a["centroidY"]), (b["centroidX"], b["centroidY"]))) < limits["minSeparationPixels"]]
    turned = way_round(centres, seen_as, limits["maxRotationDeg"])
    problems += shared + close + ([turned] if turned else []) + misplaced
    return "; ".join(problems), found
