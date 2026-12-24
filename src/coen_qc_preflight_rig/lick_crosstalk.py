"""Lick crosstalk: a contact on one spout that also registers on the other spout's detector.

Each spout has its own LicketySplit board; its LickState register (32) is one event a change, high while something
touches the spout, raw-logged by RecordHarpDevices as `LicketySplit-<Key>\\LicketySplit-<Key>_32_<DateTime>.bin` on
the Harp clock. A bridge between the two spouts' sense lines (water, or a wire) makes a contact on spout A drive B's
detector high too: B's onsets then start inside A's contacts, a fraction of a millisecond to some 15 ms after A's
onset, and only one way (BLUE-OPTO-2 from 16 Dec 2026: right onsets inside left contacts, never the reverse, on
unchanged code and registers). A mouse licking both spouts in quick succession does neither: its tongue reaches the
second spout tens of milliseconds later at the soonest, and what few onsets fall close come both ways. A bridge can
also drive both detectors within one 32 us Harp tick: the two onsets then share a timestamp, which has no direction.

So for each ordered pair (A, B), B's onsets `coupled` to A are those starting after A's last onset, by at most
`windowMs`, and, where A's offsets are known, while A is still in contact; `reverse` counts the same the other way.
Onsets of both on the same tick are `ties`, in neither. A pair is one way when `coupled` is at least `minRatio` times
`reverse` + 1, and fails, one way, by its `rule`: `count`, `coupled` at least `minCoupled`; or `share`, `coupled` at
least `minShareCoupled` and `minShare` of B's onsets (a detector that barely fires but almost only inside the other's
contacts, as a single-spout mouse's right one); and either way by rule `ties`, `ties` at least `minTies` (no mouse
touches both spouts within 32 us again and again) (config/thresholds.yml `lickCrosstalk`,
chosen from 483 runs on the four domes, 20 Nov to 23 Dec 2026, as its comment says). Onsets alone (an experiment
summary's licks) are judged by the window alone.
"""

from dataclasses import dataclass
from pathlib import Path

import numpy as np

REGISTER = 32  # LickState
EVENT, TIMESTAMPED = 3, 0x10


@dataclass(frozen=True)
class Contacts:
    """One detector's contacts: onset times, seconds on the Harp clock, sorted; off the matching offsets (the same
    length; a contact still on at the end has none and ends at infinity), None when only onsets are known."""

    on: np.ndarray
    off: np.ndarray | None = None


def harp_events(data: bytes, address: int = REGISTER) -> list[tuple[float, int]]:
    """(seconds, first payload byte) of each whole timestamped event for `address` in a Harp dump: byte 0 the message
    type (3 an event), 1 the length of the rest, 2 the address, 4 the payload type (0x10 timestamped), then u32 seconds
    and u16 ticks of 32 us, the payload and a checksum. Other messages are skipped by their length, a cut-off last one
    dropped."""
    out, i = [], 0
    while i + 2 <= len(data):
        end = i + 2 + data[i + 1]
        if end > len(data):
            break
        if data[i] == EVENT and data[i + 1] >= 10 and data[i + 2] == address and data[i + 4] & TIMESTAMPED:
            seconds = int.from_bytes(data[i + 5:i + 9], "little") + int.from_bytes(data[i + 9:i + 11], "little") * 32e-6
            out.append((seconds, data[i + 11]))
        i = end
    return out


def contacts(events: list[tuple[float, int]]) -> Contacts:
    """A detector's contacts from its LickState events in time order: on when any detector bit goes from clear to set,
    off when all are clear again. Starts from no contact, so a first event already low is no offset."""
    on, off, touching = [], [], False
    for seconds, value in events:
        if value and not touching:
            on.append(seconds)
        elif not value and touching:
            off.append(seconds)
        touching = bool(value)
    if touching:
        off.append(np.inf)
    return Contacts(np.array(on, dtype=float), np.array(off, dtype=float))


def read_contacts(paths: list[Path]) -> Contacts:
    """One detector's contacts from its register-32 files, read in name order (their `<DateTime>`)."""
    events = [e for p in sorted(paths, key=lambda p: p.name) for e in harp_events(Path(p).read_bytes())]
    return contacts(events)


def coupled_mask(a: Contacts, b_on: np.ndarray, window_s: float) -> tuple[np.ndarray, np.ndarray]:
    """Which of B's onsets are coupled to A, a mask over b_on: those starting after A's last onset at or before them, by
    at most window_s, and, where A's offsets are known, before that contact ends; and each onset's seconds from A's
    onset (NaN before A's first). An onset on the same tick as A's is a tie (ties), never coupled."""
    b_on = np.asarray(b_on, dtype=float)
    lag = np.full(len(b_on), np.nan)
    if not len(a.on) or not len(b_on):
        return np.zeros(len(b_on), dtype=bool), lag
    i = np.searchsorted(a.on, b_on, side="right") - 1
    seen = i >= 0
    lag[seen] = b_on[seen] - a.on[i[seen]]
    keep = seen & (lag > 0) & (lag <= window_s)
    if a.off is not None:
        keep[seen] &= b_on[seen] < a.off[i[seen]]
    return keep, lag


def coupled_latencies(a: Contacts, b_on: np.ndarray, window_s: float) -> np.ndarray:
    """Seconds from A's onset to each of B's onsets coupled to A (coupled_mask)."""
    keep, lag = coupled_mask(a, b_on, window_s)
    return lag[keep]


def ties(a_on: np.ndarray, b_on: np.ndarray) -> int:
    """Onsets of A and B on the same tick: a bridge driving both at once, in no direction."""
    return len(np.intersect1d(a_on, b_on))


def pair(a_name: str, a: Contacts, b_name: str, b: Contacts, limits: dict) -> dict:
    """One direction's entry: `from` A `to` B, `coupled` (B's onsets coupled to A) of `onsets` (B's), `reverse` (A's
    coupled to B), `ties` (onsets of both on the same tick), `medianLatencyMs` (null with none coupled), `rule`
    (`count`, `share`, `ties` or null: the rule it failed by, in that order), `ok` and `why`."""
    window = limits["windowMs"] / 1000
    lags = coupled_latencies(a, b.on, window)
    reverse = len(coupled_latencies(b, a.on, window))
    coupled = len(lags)
    tied = ties(a.on, b.on)
    entry = {"from": a_name, "to": b_name, "coupled": coupled, "onsets": len(b.on), "reverse": reverse, "ties": tied,
             "medianLatencyMs": round(float(np.median(lags)) * 1000, 2) if coupled else None}
    one_way = coupled >= limits["minRatio"] * (reverse + 1)
    if one_way and coupled >= limits["minCoupled"]:
        entry["rule"] = "count"
    elif one_way and coupled >= limits["minShareCoupled"] and coupled >= limits["minShare"] * len(b.on):
        entry["rule"] = "share"
    elif tied >= limits["minTies"]:
        entry["rule"] = "ties"
    else:
        entry["rule"] = None
    entry["ok"] = entry["rule"] is None
    if entry["ok"]:
        entry["why"] = ""
    elif entry["rule"] == "ties":
        entry["why"] = (
            f"{tied} of {b_name}'s {len(b.on)} onsets started on the same 32 us tick as a {a_name} onset: one contact "
            f"registers on both detectors; look for water or a wire bridging the spouts")
    else:
        entry["why"] = (
            f"{coupled} of {b_name}'s {len(b.on)} onsets started within {limits['windowMs']:g} ms of a {a_name} contact "
            f"(median {entry['medianLatencyMs']:g} ms after it), {reverse} the other way: a contact on {a_name}'s spout "
            f"registers on {b_name}'s; look for water or a wire bridging the spouts")
    return entry


def judge(detectors: dict[str, Contacts], limits: dict) -> list[dict]:
    """Every ordered pair of detectors (by name), each direction judged on its own."""
    names = sorted(detectors)
    return [pair(a, detectors[a], b, detectors[b], limits) for a in names for b in names if a != b]


def record(experiment: Path, detectors: dict[str, Contacts], limits: dict) -> dict:
    """A run's verdict: `version` 1, `experiment` (its folder's name), `passed`, `limits` as judged and `pairs` (judge's)."""
    pairs = judge(detectors, limits)
    return {"version": 1, "experiment": Path(experiment).name, "passed": all(p["ok"] for p in pairs),
            "limits": dict(limits), "pairs": pairs}


def experiment_detectors(experiment: Path) -> dict[str, Contacts]:
    """Each `LicketySplit-*` folder of an experiment folder with a register-32 file, as its contacts."""
    found = {}
    for folder in sorted(Path(experiment).glob("LicketySplit-*")):
        files = sorted(folder.glob(f"{folder.name}_{REGISTER}_*.bin"))
        if files:
            found[folder.name] = read_contacts(files)
    return found
