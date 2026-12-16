"""Whether every tile of the LED arena lit, as its camera saw it (16 Dec 2026: no person asked, the overhead camera decides,
failures named).

At each check of LedArena-Main, LedArenaTiles in src\\arena.bonsai (Preflight.cs CheckTiles) sends every tile off, then
each rig.yml tile white and off again in rig.yml's order, as the task's tile mapper does (coen-av-arena TileMapping), and
measures each state on the camera frame rig.yml's tileMapping.settleFrames frames after it is sent: one row each of the
check's `<device>.csv` (COLUMNS, Preflight.cs TileCheck.Header), `off` or `lit` (with its tile), or one `error` row saying
why nothing more was measured. Pixels are counted above rig.yml's tileMapping.threshold, the task's own test of a lit
tile's pixel. Judged against thresholds.yml's ledArena: every tile lit (minLitPixels), no light with every tile off
(maxOffPixels), and no two tiles at one place, by the pixels a later tile shares with an earlier one (maxOverlapPixels)
and by their centroids (minSeparationPixels).
"""

import csv
import math
from pathlib import Path

COLUMNS = ("state", "tile", "sentHarpTime", "frameHarpTime", "frameId", "width", "height", "meanLevel", "pixelsAbove",
           "centroidX", "centroidY", "left", "top", "right", "bottom", "overlapPixels", "overlapTile", "detail")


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


def verdict(device, limits: dict, check: Path, raw: dict | None = None) -> tuple[str, dict]:
    """("", what was seen) when every rig.yml tile lit, alone and in its own place, else why not, naming each tile that
    failed. device: the plan's LedArena entry (its settings the rig.yml entry); raw: its raw.csv measures, where the lib
    writes an error row for a part that did not finish. What was seen: `lit`, the count, `offPixels`, the most pixels
    above the threshold with every tile off, and `tiles`, each {tile, lit, pixelsAbove, centroidX, centroidY,
    overlapPixels, overlapTile} in rig.yml's order."""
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
    offs = [int(_number(r, "pixelsAbove") or 0) for r in rows if r.get("state") == "off"]
    lit = {r["tile"]: r for r in rows if r.get("state") == "lit"}
    each = []
    for tile in tiles:
        row = lit.get(tile) or {}
        pixels = int(_number(row, "pixelsAbove") or 0)
        each.append({"tile": tile, "lit": bool(row) and pixels >= limits["minLitPixels"], "pixelsAbove": pixels,
                     "centroidX": _number(row, "centroidX"), "centroidY": _number(row, "centroidY"),
                     "overlapPixels": int(_number(row, "overlapPixels") or 0), "overlapTile": row.get("overlapTile") or ""})
    found = {"lit": sum(t["lit"] for t in each), "offPixels": max(offs, default=0), "tiles": each}
    problems = []
    if dark := [t["tile"] for t in each if not t["lit"]]:
        problems.append(f"{found['lit']} of {len(tiles)} tiles lit; dark: {', '.join(dark)} "
                        f"(fewer than {limits['minLitPixels']} pixels above tileMapping.threshold {threshold})")
    if not offs:
        problems.append("no frame was measured with every tile off")
    elif found["offPixels"] > limits["maxOffPixels"]:
        problems.append(f"with every tile off {found['offPixels']} pixels are above tileMapping.threshold {threshold}: "
                        "the camera sees light the arena does not make")
    shared = [f"{t['tile']} lights {t['overlapPixels']} pixels {t['overlapTile']} lit" for t in each
              if t["lit"] and t["overlapPixels"] > limits["maxOverlapPixels"]]
    placed = [t for t in each if t["lit"] and t["centroidX"] is not None and t["centroidY"] is not None]
    close = [f"{a['tile']} and {b['tile']} at one place ({d:.1f} pixels apart)" for i, a in enumerate(placed) for b in placed[i + 1:]
             if (d := math.dist((a["centroidX"], a["centroidY"]), (b["centroidX"], b["centroidY"]))) < limits["minSeparationPixels"]]
    problems += shared + close
    return "; ".join(problems), found
