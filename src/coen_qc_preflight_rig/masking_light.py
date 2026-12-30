"""The masking light seen by the Zapit camera (Pip, 30 Dec 2026): it goes on and off as it is told.

At a check of Camera-Zapit on a rig whose wiring has a ZapitTrigger line, which lights the masking light, the workflow
flashes the line (Preflight.cs MaskingLightFlashes) and writes each frame's mean grey level as the check's
MaskingLight.csv, `seconds,half,on,mean`: dark, lit, dark, lit... dark, half by half. Each flash is held to the dark
halves on both sides of it, so a slow drift of the room's light is not taken for it: its rise is its mean level less
theirs. The first `settleMs` of each half is left out (on BLUE-OPTO-2 the camera saw the light about 60 ms after the
line rose and lost it about 165 ms after it fell). Every flash must rise by `minRise` or more: a light that stays on, or
never comes on, rises by none. While `fails` is false (minRise not yet set from a rig) it is recorded and fails nothing.
"""

import csv
from pathlib import Path

import numpy as np

FILE = "MaskingLight.csv"
CAMERA, LINE = "Camera-Zapit", "ZapitTrigger"


def path(check: Path) -> Path:
    return Path(check) / FILE


def wired(rig) -> bool:
    """Whether a Behavior board's wiring has the ZapitTrigger line."""
    return any(getattr(line, "device", None) == LINE for board in rig.behavior_board.values() if board.wiring
               for line in (getattr(board.wiring, name, None) for name in type(board.wiring).model_fields))


def levels(check: Path, settle_ms: float) -> list[tuple[bool, float]] | None:
    """Each half's (told on, mean grey level) in order, its settling left out; None with no file. A half with no frame
    is nan."""
    if not path(check).is_file():
        return None
    halves: dict[int, tuple[bool, list[tuple[float, float]]]] = {}
    with open(path(check), newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            halves.setdefault(int(row["half"]), (row["on"] == "1", []))[1].append((float(row["seconds"]), float(row["mean"])))
    if not halves:
        return []
    half_s = HALF_SECONDS
    out = []
    for k in range(HALVES):
        kept = [m for t, m in halves.get(k, (False, []))[1] if t - k * half_s >= settle_ms / 1000]
        out.append((k % 2 == 1, float(np.mean(kept)) if kept else float("nan")))
    return out


HALF_SECONDS, HALVES = 0.6, 11  # MaskingLightFlashes' (tests hold them equal)


def verdict(check: Path, limits: dict) -> tuple[str, dict]:
    """Why the light failed the camera (seen), or "" while the limits' `fails` is false, with what was seen (`why` kept in it then)."""
    why, found = seen(check, limits)
    if why and not limits["fails"]:
        return "", {"maskingLight": {**found.get("maskingLight", {}), "why": why}}
    return why, found


def seen(check: Path, limits: dict) -> tuple[str, dict]:
    """("", what was seen) when every flash brightened the camera's picture, else why not. What was seen: `maskingLight`,
    with `seen` of `flashes`, each flash's `rises` and the `dark` level, in grey levels of 255."""
    found = levels(check, limits["settleMs"])
    if found is None:
        return f"the masking light was not tested: no {FILE} in the check", {}
    if not found or any(np.isnan(level) for _, level in found):
        return "the masking light was not seen: the camera sent no frames for part of its flashes", {}
    level = [m for _, m in found]
    rises = [level[k] - (level[k - 1] + level[k + 1]) / 2 for k in range(1, len(level), 2)]
    count = sum(r >= limits["minRise"] for r in rises)
    out = {"maskingLight": {"seen": count, "flashes": len(rises), "rises": [round(r, 3) for r in rises],
                            "dark": round(float(np.mean(level[::2])), 3)}}
    if count == len(rises):
        return "", out
    return (f"the masking light was seen in {count} of {len(rises)} flashes: check its power and its cable to the board's "
            f"{LINE} line, and that nothing covers the camera"), out
