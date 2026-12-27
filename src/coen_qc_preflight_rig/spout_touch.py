"""The water bridge check: with no mouse, a touch on one spout must not register on the other spout's LicketySplit.

BLUE-OPTO-2 from 16 Dec 2026: left contacts also drove the right detector, 0.4 to 15 ms later, on unchanged code (water
bridging the spouts; lick_crosstalk judges a run for it). A bridge alone sends nothing, so the check needs a contact: at
each check of the lick detectors the person at the rig touches each spout in turn (the Preflight page says so) while
the workflow writes every LickState event of every detector for 15 s (src\\dome.bonsai and src\\arena.bonsai
SpoutTouches, Preflight.cs WriteLickTouches) as the check's LickTouches.csv, `device,harpTime,value`. A detector's onset
is linked to another detector when it is tied to one of the other's (lick_crosstalk.tied: within TIE_TICKS, 64 us), or
is coupled to the other's contact (lick_crosstalk.coupled_mask: within lickCrosstalk's windowMs after its onset,
while it lasts): a person touching one spout at a time does neither, but a finger on both at once looks the same. More
than `maxLinked` linked onsets fail the detector as bridged; its other onsets are its own touches, `minTouches` or more
needed, or the spout was not touched or its detector reads no contact.
"""

import csv
from pathlib import Path

import numpy as np

from coen_qc_preflight_rig.lick_crosstalk import TIE_TICKS, TICK_S, Contacts, contacts, coupled_mask, tied

FILE = "LickTouches.csv"
COLUMNS = ("device", "harpTime", "value")


def path(check: Path) -> Path:
    return Path(check) / FILE


def read(check: Path) -> dict[str, Contacts] | None:
    """Each detector's contacts in the check's LickTouches.csv, by its rows' time; None with no file. A detector with no
    rows has no contacts."""
    if not path(check).is_file():
        return None
    events: dict[str, list[tuple[float, int]]] = {}
    with open(path(check), newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            events.setdefault(row["device"], []).append((float(row["harpTime"]), int(row["value"])))
    return {name: contacts(sorted(rows)) for name, rows in events.items()}


def verdict(name: str, detectors: list[str], found: dict[str, Contacts] | None, window_ms: float, limits: dict) -> tuple[str, dict]:
    """("", what was found) when `name`'s spout was touched `minTouches` times or more with no more than `maxLinked`
    onsets linked to another detector of `detectors`, else why not. What was found: `touches` (its own onsets),
    `linked` (those linked), `linkedFrom` (the detector most of them came with, null for none) and `linkedMedianMs`
    (their median seconds after its onsets, ms, null for none or ties alone)."""
    if found is None:
        return f"the spouts' touches were not recorded: no {FILE} in the check", {}
    own = found.get(name, Contacts(np.array([]), np.array([])))
    linked = np.zeros(len(own.on), dtype=bool)
    lags, by = [], {}
    for other in detectors:
        if other == name:
            continue
        theirs = found.get(other, Contacts(np.array([])))
        coupled, lag = coupled_mask(theirs, own.on, window_ms / 1000)
        ties = tied(theirs.on, own.on)
        by[other] = int((coupled | ties).sum())
        lags += list(lag[coupled] * 1000)
        linked |= coupled | ties
    touches, n_linked = int((~linked).sum()), int(linked.sum())
    source = max(by, key=by.get) if n_linked else None
    median = round(float(np.median(lags)), 2) if lags else None
    out = {"touches": touches, "linked": n_linked, "linkedFrom": source, "linkedMedianMs": median}
    if n_linked > limits["maxLinked"]:
        after = f" (median {median:g} ms after it)" if median is not None else f" (within {TIE_TICKS * TICK_S * 1e6:g} us)"
        return (f"{n_linked} of its {len(own.on)} contacts came with a touch on {source}'s spout{after}: water or a wire "
                f"bridges the spouts, or both were touched at once; dry both spouts, then Retest, touching one at a "
                f"time", out)
    if touches < limits["minTouches"]:
        said = f"{touches} touch{'' if touches == 1 else 'es'}"
        return (f"{said} registered, {limits['minTouches']} needed: touch this spout 5 times while the check runs, then "
                f"Retest", out)
    return "", out
