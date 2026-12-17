"""Whether every tile of the LED arena lit, as its camera saw it (16 Dec 2026: no person asked, the overhead camera decides,
failures named).

At each check of LedArena-Main, LedArenaTiles in src\\arena.bonsai (Preflight.cs CheckTiles) sends every tile off, then
each rig.yml tile white and off again in rig.yml's order, as the task's tile mapper does (coen-av-arena TileMapping), and
measures each state on the camera frame rig.yml's tileMapping.settleFrames frames after it is sent: one row each of the
check's `<device>.csv` (COLUMNS, Preflight.cs TileCheck.Header), `off` or `lit` (with its tile), then a `zone` row a tile,
or one `error` row saying why nothing more was measured. Pixels are counted above rig.yml's tileMapping.threshold, a lit
tile's leaving out those already above it on the off frame before, as the task's tile mapper takes them. Judged against
thresholds.yml's ledArena, by the task's own rules (coen-av-arena TileMapper.cs; the two must move together): every tile
lit (minLitPixels), no more than maxSharedLitFraction of a tile's pixels lit by an earlier tile (the task's
MaxSharedLitFraction), no tile's zone under minZoneMedianFraction of the median tile's (MinZoneMedianFraction), and two
tiles' centroids apart (minSeparationPixels). Light with every tile off is recorded (offPixels), never failed: the task
leaves it out. Each tile is also seen in its own rig.yml place (maxPlaceErrorCm, `places`), so two tiles swapped in the
wiring or in rig.yml fail, though each lights alone.

The floor's cm are as the overhead camera sees it (the lab's convention, app-rig-control led_map.py): xCm grows to the
right and yCm down the image, tile01 (5, 5) top left.
"""

import csv
import math
from pathlib import Path

import numpy as np

COLUMNS = ("state", "tile", "sentHarpTime", "frameHarpTime", "frameId", "width", "height", "meanLevel", "pixelsAbove",
           "centroidX", "centroidY", "left", "top", "right", "bottom", "overlapPixels", "overlapTile", "zonePixels", "detail")


def path(check: Path, device: str) -> Path:
    """Where the workflow writes the tiles' rows: the check's `<device>.csv`, LedArena-Main.csv."""
    return Path(check) / f"{device}.csv"


def read(file: Path) -> list[dict]:
    """The rows as written; raises ValueError for a file that is not the tile check's, OSError for none."""
    with open(file, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        if tuple(reader.fieldnames or ()) != COLUMNS:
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
MIN_SPREAD = 0.05  # tiles fit in two dimensions only if their spread across their main line is this share of their spread along it


def _on_a_line(points) -> bool:
    """Whether the points lie on or near one line, so an affine fit to them is undetermined or ill-conditioned."""
    spread = np.linalg.svd(np.asarray(points, float) - np.mean(points, axis=0), compute_uv=False)
    return len(spread) < 2 or spread[1] <= MIN_SPREAD * spread[0]


def places(seen: dict[str, tuple[float, float]], centres: dict[str, tuple[float, float]], limit: float) -> tuple[dict, list[str], dict]:
    """Each lit tile's place error in cm, the problems naming tiles off their place, and the camera's view the fit found
    (`view`), {} with no fit. seen: each lit tile's centroid in
    pixels; centres: every rig.yml tile's (xCm, yCm). The camera's pixels are fitted to rig.yml's cm by least squares over
    an affine map (any scale, rotation, mirror or tilt of the camera). A tile's error is its distance from where the other
    tiles put it: its leave-one-out residual (e / (1 - h), h its leverage), so a far-off tile cannot pull the fit onto
    itself. While the worst of these is over `limit` that tile is dropped and the rest refitted, keeping more than half the
    tiles: a wrong tile or two drop out and are judged against the right ones. When the dropping stops at half the tiles
    with a kept tile still off, no fit was found and the check fails whole, naming no tile, as nothing then says which
    tiles are right (a better fit may exist: the search is greedy, so the message says only that none was found). Tiles
    fitted on or near one line (MIN_SPREAD), in rig.yml or as the camera saw them, fix no fit: no errors, a problem saying
    the places cannot be checked, and no view."""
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
    px = np.array([[*seen[t], 1.0] for t in names])
    cm = np.array([centres[t] for t in names])
    keep = list(range(len(names)))
    floor = max(MIN_FIT_TILES - 1, len(names) // 2 + 1)
    while True:
        if _on_a_line(cm[keep]) or _on_a_line(px[keep, :2]):
            return {}, [f"the {len(keep)} lit tiles fitted lie on one line, in rig.yml or as the camera saw them: their "
                        "places and the camera's view cannot be checked"], {}
        fit = np.linalg.lstsq(px[keep], cm[keep], rcond=None)[0]
        leverage = np.einsum("ij,jk,ik->i", px[keep], np.linalg.pinv(px[keep].T @ px[keep]), px[keep])
        left_out = np.linalg.norm(cm[keep] - px[keep] @ fit, axis=1) / np.maximum(1 - leverage, 1e-9)
        worst = int(np.argmax(left_out))
        if left_out[worst] <= limit or len(keep) <= floor:
            break
        del keep[worst]
    put = px @ fit  # where the fit puts each tile's centroid, in rig.yml's cm
    error = np.linalg.norm(cm - put, axis=1)
    error[keep] = left_out
    errors = {t: round(float(e), 2) for t, e in zip(names, error)}
    if left_out[worst] > limit:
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
    determinant negative, as image y and yCm both point down. A mirrored view is either a mirrored camera image or a
    mirrored layout (in the wiring or rig.yml): recorded, never failed, as a camera may be set to mirror. A whole-arena
    flip or turn in the wiring or rig.yml looks the same as a turned or mirrored camera."""
    axes = np.linalg.inv(fit[:2].T)  # pixels a cm along the floor's x (column 0) and y (column 1); the image's y is down
    turn = math.degrees(math.atan2(-axes[1, 0], axes[0, 0]))
    return {"cameraRotationDeg": round(turn if turn > -180 else 180.0, 1), "mirrored": bool(np.linalg.det(axes) < 0)}


def verdict(device, limits: dict, check: Path, raw: dict | None = None) -> tuple[str, dict]:
    """("", what was seen) when every rig.yml tile lit, alone and in its own place, else why not, naming each tile that
    failed. device: the plan's LedArena entry (its settings the rig.yml entry); raw: its raw.csv measures, where the lib
    writes an error row for a part that did not finish. What was seen: `lit`, the count, `offPixels`, the most pixels
    above the threshold with every tile off (recorded, never failed), `cameraRotationDeg` and `mirrored` (`view`, None with no
    fit), and `tiles`, each {tile, lit, pixelsAbove, centroidX, centroidY, overlapPixels, overlapTile, zonePixels,
    placeErrorCm} in rig.yml's order, placeErrorCm (`places`) None for a tile not placed."""
    if raw and "error" in raw:
        return raw["error"][1] or raw["error"][0] or "failed", {}
    tiles = list(device.settings.tiles)
    threshold = device.settings.tile_mapping.threshold
    file = path(check, device.name)
    if not file.is_file():
        return f"the tiles were not measured: no {file.name} in the check", {}
    try:
        rows = read(file)
    except (OSError, ValueError) as error:
        return f"{file.name} does not read: {error}", {}
    if errors := [r.get("detail") or "failed" for r in rows if r.get("state") == "error"]:
        return "; ".join(errors), {}
    if not tiles:
        return f"rig.yml's ledArena {device.instance} has no tiles to light", {}
    offs = [int(_number(r, "pixelsAbove") or 0) for r in rows if r.get("state") == "off"]  # each off frame's pixels
    lit = {r["tile"]: r for r in rows if r.get("state") == "lit"}
    zones = {r["tile"]: int(_number(r, "zonePixels") or 0) for r in rows if r.get("state") == "zone"}
    each = []
    for tile in tiles:
        row = lit.get(tile) or {}
        pixels = int(_number(row, "pixelsAbove") or 0)
        each.append({"tile": tile, "lit": bool(row) and pixels >= limits["minLitPixels"], "pixelsAbove": pixels,
                     "centroidX": _number(row, "centroidX"), "centroidY": _number(row, "centroidY"),
                     "overlapPixels": int(_number(row, "overlapPixels") or 0), "overlapTile": row.get("overlapTile") or "",
                     "zonePixels": zones.get(tile, 0)})
    seen = {t["tile"]: (t["centroidX"], t["centroidY"]) for t in each
            if t["lit"] and t["centroidX"] is not None and t["centroidY"] is not None}
    centres = {name: (tile.x_cm, tile.y_cm) for name, tile in device.settings.tiles.items()}
    errors, misplaced, seen_as = places(seen, centres, limits["maxPlaceErrorCm"])
    for t in each:
        t["placeErrorCm"] = errors.get(t["tile"])
    found = {"lit": sum(t["lit"] for t in each), "offPixels": max(offs, default=0),
             "cameraRotationDeg": seen_as.get("cameraRotationDeg"), "mirrored": seen_as.get("mirrored"), "tiles": each}
    problems = []
    if dark := [t["tile"] for t in each if not t["lit"]]:
        problems.append(f"{found['lit']} of {len(tiles)} tiles lit; dark: {', '.join(dark)} "
                        f"(fewer than {limits['minLitPixels']} pixels above tileMapping.threshold {threshold})")
    if not offs:
        problems.append("no frame was measured with every tile off")
    if not zones:
        problems.append("no tile's zone was measured")
    # The task's rules (coen-av-arena TileMapper.cs TileMapping.Capture and SmallZones), the same numbers in thresholds.yml.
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
    problems += shared + close + misplaced
    return "; ".join(problems), found
