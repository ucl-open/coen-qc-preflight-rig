"""The water bridge check: with no mouse, a touch on one spout must not register on the other spout's LicketySplit.

BLUE-OPTO-2 from 16 Dec 2026: left contacts also drove the right detector, 0.4 to 15 ms later, on unchanged code (water
bridging the spouts; lick_crosstalk judges a run for it). A bridge alone sends nothing, so the check needs a contact: at
each check of the lick detectors the workflow waits until each spout has been touched `minTouches` times, 55 s at most,
the Preflight page asking the person at the rig for them, and writes every LickState event of every detector meanwhile
(src\\dome.bonsai and src\\arena.bonsai SpoutTouches, Preflight.cs WriteLickTouches) as the check's LickTouches.csv,
`device,harpTime,value`. It counts contacts only: a bridged one among them, so a spout driven by the other's touches ends
the wait sooner, and which contacts are linked is decided here. A detector's onset
is linked to another detector when it is tied to one of the other's (lick_crosstalk.tied: within TIE_TICKS, 64 us), or
is coupled to the other's contact (lick_crosstalk.coupled_mask on the onsets alone: within lickCrosstalk's windowMs
after its onset, whether or not it still lasts, as a weak bridge's echo can come after a short tap has ended): a person touching one spout at a time does neither, but a finger on both at once looks the same. More
than `maxLinked` linked onsets fail both detectors of the pair as bridged, the one driven and the one driving it; a
detector's other onsets are its own touches, `minTouches` or more needed, or the spout was not touched or its detector
reads no contact. An onset less than `minTouchGapMs` after the spout's last contact ended is the same touch bouncing. A
row whose time is garbled, late (a board's torn timestamp, 1.0977 s ahead) or early, keeps its place in the file. A retest of
one detector needs the other spouts touched too, as its bridge shows only then, and fails on a bridge that shows on a
detector it does not judge: that one's entry in the record, from an earlier check, would not say it.
"""

import csv
from pathlib import Path

import numpy as np

from coen_qc_preflight_rig.lick_crosstalk import TIE_TICKS, TICK_S, Contacts, contacts, coupled_mask, in_order, tied

FILE = "LickTouches.csv"
COLUMNS = ("device", "harpTime", "value")


def path(check: Path) -> Path:
    return Path(check) / FILE


def read(check: Path) -> dict[str, Contacts] | None:
    """Each detector's contacts in the check's LickTouches.csv; None with no file. A detector with no rows has no
    contacts. Its rows are in the order its board sent them, so one out of time order (lick_crosstalk.in_time_order) is
    garbled, late or early: its state still counts, at the time of the next row in order (the last's after it)."""
    if not path(check).is_file():
        return None
    events: dict[str, list[tuple[float, int]]] = {}
    with open(path(check), newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            events.setdefault(row["device"], []).append((float(row["harpTime"]), int(row["value"])))
    return {name: contacts(_ordered(rows)) for name, rows in events.items()}


def _ordered(rows: list[tuple[float, int]]) -> list[tuple[float, int]]:
    """The rows with each garbled time replaced (read), no other row's moved. As Preflight.cs WriteLickTouches does."""
    kept = in_order([t for t, _ in rows])
    taken = np.searchsorted(kept, np.arange(len(rows))).clip(max=len(kept) - 1)
    return [(rows[kept[k]][0], value) for k, (_, value) in zip(taken, rows)]


def _said(touches: int) -> str:
    return f"{touches} touch{'' if touches == 1 else 'es'}"


def touches(c: Contacts, gap_ms: float) -> np.ndarray:
    """Which contacts are touches, a mask: those starting at least gap_ms after the contact before ended, so one chattering
    or bouncing at release is one. An end not before the next onset is a garbled row's (read), so that gap runs from its
    contact's onset. As Preflight.cs WriteLickTouches counts, half a tick under included."""
    since = np.where(c.off[:-1] < c.on[1:], c.off[:-1], c.on[:-1])
    return np.r_[True, c.on[1:] - since >= gap_ms / 1000 - TICK_S / 2][:len(c.on)]


def _contacts(found: dict[str, Contacts], name: str) -> Contacts:
    return found.get(name, Contacts(np.array([]), np.array([])))


def _links(name: str, others: list[str], found: dict[str, Contacts], window_ms: float) -> tuple[np.ndarray, str | None, float | None]:
    """Which of `name`'s onsets are linked to one of `others`' (coupled or tied), the detector most of them came with
    (None for none) and their median ms after its onsets (None for none or ties alone)."""
    on = _contacts(found, name).on
    linked, lags, by = np.zeros(len(on), dtype=bool), [], {}
    for other in others:
        if other == name:
            continue
        theirs = _contacts(found, other)
        coupled, lag = coupled_mask(Contacts(theirs.on), on, window_ms / 1000)  # windowMs alone decides
        ties = tied(theirs.on, on)
        by[other] = int((coupled | ties).sum())
        lags += list(lag[coupled] * 1000)
        linked |= coupled | ties
    return linked, max(by, key=by.get) if linked.any() else None, round(float(np.median(lags)), 2) if lags else None


def _bridged(whose: str, linked: np.ndarray, source: str, median: float | None) -> str:
    after = f" (median {median:g} ms after it)" if median is not None else f" (within {TIE_TICKS * TICK_S * 1e6:g} us)"
    return (f"{int(linked.sum())} of {whose} {len(linked)} contacts came with a touch on {source}'s spout{after}: water or a "
            f"wire bridges the spouts, or both were touched at once; dry both spouts, then Retest, touching one at a time")


def verdict(name: str, detectors: list[str], found: dict[str, Contacts] | None, window_ms: float, limits: dict,
            judged: list[str] | None = None) -> tuple[str, dict]:
    """("", what was found) when `name`'s spout was touched `minTouches` times or more and no bridge shows, else why not.
    A bridge is more than `maxLinked` onsets of one detector linked to another's, and fails both, whichever is `name`.
    What was found: `touches` (its own, of the contacts `touches` counts), `linked` (its onsets linked to another detector of
    `detectors`), `linkedFrom` (the detector most of them came with, null for none) and `linkedMedianMs` (their median
    after its onsets, ms, null for none or ties alone). `judged`: the detectors this check judges, every one unless
    given. Another, whose entry this check does not write, fails `name` when it is linked to any detector, or has fewer
    than `minTouches` touches of its own, as nothing then tested the bridge (in a full check it fails itself)."""
    if found is None:
        return f"the spouts' touches were not recorded: no {FILE} in the check", {}
    linked, source, median = _links(name, detectors, found, window_ms)
    needed, gap = limits["minTouches"], limits["minTouchGapMs"]
    own = int((touches(_contacts(found, name), gap) & ~linked).sum())
    out = {"touches": own, "linked": int(linked.sum()), "linkedFrom": source, "linkedMedianMs": median}
    if linked.sum() > limits["maxLinked"]:
        return _bridged("its", linked, source, median), out
    others = [d for d in detectors if d != name]
    unjudged = [d for d in others if judged is not None and d not in judged]
    for other in others:
        theirs, source, median = _links(other, detectors if other in unjudged else [name], found, window_ms)
        if theirs.sum() > limits["maxLinked"]:
            return _bridged(f"{other}'s", theirs, source, median), out
    if own < needed:
        return (f"{_said(own)} registered, {needed} needed: touch this spout {needed} times while the check runs, "
                f"then Retest", out)
    for other in unjudged:
        there = int((touches(_contacts(found, other), gap) & ~_links(other, detectors, found, window_ms)[0]).sum())
        if there < needed:
            return (f"{_said(there)} registered on {other}'s spout, {needed} needed to find a bridge: touch each "
                    f"spout {needed} times while the check runs, then Retest", out)
    return "", out
