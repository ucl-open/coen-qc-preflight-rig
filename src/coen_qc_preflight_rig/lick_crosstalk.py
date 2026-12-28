"""Lick crosstalk: a contact on one spout that also registers on the other spout's detector.

Each spout has its own LicketySplit board; its LickState register (32) is one event a change, high while something
touches the spout, raw-logged by RecordHarpDevices as `LicketySplit-<Key>\\LicketySplit-<Key>_32_<DateTime>.bin` on
the Harp clock. A bridge between the two spouts' sense lines (water, or a wire) makes a contact on spout A drive B's
detector high too: B's onsets then start inside A's contacts, a fraction of a millisecond to some 15 ms after A's
onset, and only one way (BLUE-OPTO-2 from 16 Dec 2026: right onsets inside left contacts, never the reverse, on
unchanged code and registers). A mouse licking both spouts in quick succession does neither: its tongue reaches the
second spout tens of milliseconds later at the soonest, and what few onsets fall close come both ways. A bridge could
also drive both detectors at once (so far seen only in simulation): the two boards would stamp the onsets within a tick
or two of 32 us, in either order, so they have no direction.

So for each ordered pair (A, B), B's onsets `coupled` to A are those starting after A's last onset, by at most
`windowMs`, and, where A's offsets are known, while A is still in contact; `reverse` counts the same the other way.
Onsets of both at most TIE_TICKS (2, 64 us) apart are `ties`, in neither. A pair is one way when `coupled` is at least `minRatio` times
`reverse` + 1, and fails, one way, by its `rule`: `count`, `coupled` at least `minCoupled`; or `share`, `coupled` at
least `minShareCoupled` and `minShare` of B's onsets (a detector that barely fires but almost only inside the other's
contacts, as a single-spout mouse's right one); and either way by rule `ties`, `ties` at least `minTies` and at least
`minTieRatio` times `near`, the onsets 3 to NEAR_TICKS apart (a mouse touching both spouts almost at once spreads its
onsets over several ticks; the rule guards a bridge driving both detectors at once, seen only in simulation: in the
recount of 941 real two-detector runs, 28 May to 23 Dec 2026, no bridged onset came within 2 ticks of the other's, the
17 real bridges failing by count or share, a fast bridge's onsets falling 3 to 10 ticks apart) (config/thresholds.yml
`lickCrosstalk`, chosen from 483 runs on the four domes, 20 Nov to 23 Dec 2026, and simulation, and recounted on the
941 runs, as its comment says, with what it cannot catch). Onsets alone (an experiment summary's licks) are judged by
the window alone. A pair fails by rule `unreadable`, no bridge, when either detector has more than `maxDropped` events
out of time order (in_time_order: a board's clock that stepped back mid-file), or a file of at least one message's
bytes (WIDTH) with no Harp message of any type passing its checksum (noise, zeros or every checksum bad): its counts
cannot be judged.
"""

from bisect import bisect_right
from dataclasses import dataclass
from pathlib import Path

import numpy as np

REGISTER = 32  # LickState
READ, WRITE, EVENT, ERROR, U8_TIMESTAMPED, WIDTH = 1, 2, 3, 0x08, 0x11, 13
TICK_S = 32e-6  # the Harp clock's tick
# Onsets of both detectors at most TIE_TICKS apart are a tie: two boards stamp one instant up to a tick or so apart, in
# either order. Compared at half a tick over, so float tick times land on the right side; 3 ticks (96 us) is a real
# two-spout mouse's (GREEN-DOME-1, 23 Nov 2026, tests/fixtures).
TIE_TICKS = 2
TIE_S = (TIE_TICKS + 0.5) * TICK_S
# Onsets of both 3 to NEAR_TICKS apart are `near`, the band ties are weighed against: a simultaneous-drive bridge's
# onsets would sit at 0 to TIE_TICKS (simulation; BLUE-OPTO-2's real bridge came 7 ticks at the closest, and when fast
# filled this band instead, its count rule catching it), while a mouse touching both spouts almost at once spreads its
# onsets over several ticks (GREEN-DOME-1's fixture: 1 tie, 5 near, at 2, 3, 3, 3, 4 and 5 ticks), and chance fills the
# near band 16/5 times as fast as the ties.
NEAR_TICKS = 10
NEAR_S = (NEAR_TICKS + 0.5) * TICK_S


@dataclass(frozen=True)
class Contacts:
    """One detector's contacts: onset times, seconds on the Harp clock, sorted; off the matching offsets (the same
    length; a contact still on at the end has none and ends at infinity), None when only onsets are known; dropped the
    events read but left out as out of time order (in_time_order); unread the files of at least WIDTH bytes with no
    message of any type (any_message)."""

    on: np.ndarray
    off: np.ndarray | None = None
    dropped: int = 0
    unread: int = 0


def harp_events(data: bytes, address: int = REGISTER) -> list[tuple[float, int]]:
    """(seconds, detectors' byte) of each whole LickState message to `address` in a Harp dump. A message is WIDTH bytes:
    type (3, event), the length of the rest (11), address, port, payload type (0x11, timestamped U8), u32 seconds and
    u16 ticks of 32 us, the byte, and a checksum (the low byte of the sum of the rest). One with another header or failing
    its checksum is skipped and reading goes on from the next whole message, as app-rig-control's licks.harp_events
    reads, so one bad byte costs one message, not the rest of the file; a crash's trailing zeros and a cut-off last
    message are dropped."""
    start = bytes([EVENT, WIDTH - 2, address])
    out, i = [], 0
    while i + WIDTH <= len(data):
        m = data[i:i + WIDTH]
        if m[:3] == start and m[4] == U8_TIMESTAMPED and sum(m[:-1]) & 0xFF == m[-1]:
            out.append((int.from_bytes(m[5:9], "little") + int.from_bytes(m[9:11], "little") * TICK_S, m[11]))
            i += WIDTH
        elif not any(data[i:]):
            break
        else:
            i = data.find(start, i + 1)
            if i == -1:
                break
    return out


def any_message(data: bytes, address: int = REGISTER) -> bool:
    """Whether a Harp dump holds a whole message of any type (read, write or event, or an error reply) to `address`
    passing its checksum: type, the length of the rest (at least address, port, payload type and checksum), address,
    port 255 (the device), ..., checksum. A never-licked spout's file may hold only a read or write reply, no event;
    noise passes this at about 1 offset in 700 million. Called only for a file that yielded no event."""
    for i in range(len(data) - 5):
        end = i + 2 + data[i + 1]
        if (data[i] & ~ERROR in (READ, WRITE, EVENT) and data[i + 1] >= 4 and data[i + 2] == address
                and data[i + 3] == 255 and end <= len(data) and sum(data[i:end - 1]) & 0xFF == data[end - 1]):
            return True
    return False


def in_time_order(events: list[tuple[float, int]]) -> list[tuple[float, int]]:
    """The most events, kept in file order, whose times never go back (the longest such subsequence). One board's clock
    only runs forward, so an event out of that order is not real: the 8-bit checksum lets about 1 in 256 garbled
    messages through after a resync, each with a garbage time. Sorting would keep such an event and move it to its
    garbage time, among real contacts or hours away as a stray onset; dropping only an event earlier than the one before
    would drop every real event after one stamped hours ahead. The longest subsequence drops the stray event either way.
    A stray event whose time happens to fall between its neighbours', or the last event stamped later, cannot be told
    from a real one and is kept."""
    return [events[i] for i in in_order([t for t, _ in events])]


def in_order(times: list[float]) -> list[int]:
    """Where in_time_order's events are among theirs, by their times."""
    tails, ends, before = [], [], [-1] * len(times)  # tails[k]: the least last time of an in-order k + 1 events
    for i, t in enumerate(times):
        k = bisect_right(tails, t)
        before[i] = ends[k - 1] if k else -1
        if k == len(tails):
            tails.append(t)
            ends.append(i)
        else:
            tails[k], ends[k] = t, i
    keep, i = [], ends[-1] if ends else -1
    while i >= 0:
        keep.append(i)
        i = before[i]
    return keep[::-1]


def contacts(events: list[tuple[float, int]]) -> Contacts:
    """A detector's contacts from its LickState events in time order: on when any detector bit goes from clear to set,
    off when all are clear again, so an event repeating the state changes nothing. Starts from no contact, so a first
    event already low is no offset."""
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
    """One detector's contacts from its register-32 files, read in name order (their `<DateTime>`), events out of time
    order dropped (in_time_order) and counted, and the files counted that hold at least one whole message's bytes but
    no message of any type passing its checksum (any_message; a file of only a read or write reply is a spout never
    touched, no contacts). Only none counts: a real single-contact detector writes 2 events, and a run that stops
    mid-block loses only its cut-off last message (the recount of 26 Dec 2026: 18 files of 2 events, 38 cut at 4,096
    bytes)."""
    events, unread = [], 0
    for p in sorted(paths, key=lambda p: p.name):
        data = Path(p).read_bytes()
        found = harp_events(data)
        unread += len(data) >= WIDTH and not found and not any_message(data)
        events += found
    kept = in_time_order(events)
    found = contacts(kept)
    return Contacts(found.on, found.off, len(events) - len(kept), unread)


def gaps(a_on: np.ndarray, b_on: np.ndarray) -> np.ndarray:
    """Seconds from each of B's onsets to the nearest of A's, either side (infinity with A empty)."""
    b_on = np.asarray(b_on, dtype=float)
    if not len(a_on) or not len(b_on):
        return np.full(len(b_on), np.inf)
    i = np.searchsorted(a_on, b_on)
    before = np.abs(b_on - a_on[np.clip(i - 1, 0, len(a_on) - 1)])
    after = np.abs(a_on[np.clip(i, 0, len(a_on) - 1)] - b_on)
    return np.minimum(before, after)


def tied(a_on: np.ndarray, b_on: np.ndarray) -> np.ndarray:
    """Which of B's onsets are within TIE_TICKS of one of A's: a bridge driving both at once, in no direction."""
    return gaps(a_on, b_on) <= TIE_S


def coupled_mask(a: Contacts, b_on: np.ndarray, window_s: float) -> tuple[np.ndarray, np.ndarray]:
    """Which of B's onsets are coupled to A, a mask over b_on: those starting after A's last onset at or before them, by
    at most window_s, and, where A's offsets are known, before that contact ends; and each onset's seconds from A's
    onset (NaN before A's first). An onset tied to one of A's (tied) is never coupled."""
    b_on = np.asarray(b_on, dtype=float)
    lag = np.full(len(b_on), np.nan)
    if not len(a.on) or not len(b_on):
        return np.zeros(len(b_on), dtype=bool), lag
    i = np.searchsorted(a.on, b_on, side="right") - 1
    seen = i >= 0
    lag[seen] = b_on[seen] - a.on[i[seen]]
    keep = seen & (lag <= window_s) & ~tied(a.on, b_on)
    if a.off is not None:
        keep[seen] &= b_on[seen] < a.off[i[seen]]
    return keep, lag


def coupled_latencies(a: Contacts, b_on: np.ndarray, window_s: float) -> np.ndarray:
    """Seconds from A's onset to each of B's onsets coupled to A (coupled_mask)."""
    keep, lag = coupled_mask(a, b_on, window_s)
    return lag[keep]


def _band(a_on: np.ndarray, b_on: np.ndarray, low_s: float, high_s: float) -> int:
    """Onsets of one with the nearest of the other over low_s and at most high_s away: the fewer of the two ways round."""
    return int(min(((g > low_s) & (g <= high_s)).sum() for g in (gaps(a_on, b_on), gaps(b_on, a_on))))


def ties(a_on: np.ndarray, b_on: np.ndarray) -> int:
    """Ties between A's and B's onsets: the fewer of A's tied to B's and B's tied to A's, the same either way round."""
    return _band(a_on, b_on, -1.0, TIE_S)


def near(a_on: np.ndarray, b_on: np.ndarray) -> int:
    """Onsets of both 3 to NEAR_TICKS apart, counted as ties are: the band a mouse's ties come with and a bridge's not."""
    return _band(a_on, b_on, TIE_S, NEAR_S)


def pair(a_name: str, a: Contacts, b_name: str, b: Contacts, limits: dict) -> dict:
    """One direction's entry: `from` A `to` B, `coupled` (B's onsets coupled to A) of `onsets` (B's), `reverse` (A's
    coupled to B), `ties` (onsets of both at most TIE_TICKS apart), `near` (3 to NEAR_TICKS apart), `medianLatencyMs`
    (null with none coupled), `rule` (`unreadable`, `count`, `share`, `ties` or null: the rule it failed by, in that
    order), `ok` and `why`. `unreadable` is no bridge: more than `maxDropped` of A's or B's events out of time order, a
    board's clock that stepped back mid-file, or a file of A's or B's with no message of any type, either leaving the
    counts unjudgeable."""
    window = limits["windowMs"] / 1000
    lags = coupled_latencies(a, b.on, window)
    reverse = len(coupled_latencies(b, a.on, window))
    coupled = len(lags)
    tied, close = ties(a.on, b.on), near(a.on, b.on)
    entry = {"from": a_name, "to": b_name, "coupled": coupled, "onsets": len(b.on), "reverse": reverse, "ties": tied,
             "near": close, "medianLatencyMs": round(float(np.median(lags)) * 1000, 2) if coupled else None}
    one_way = coupled >= limits["minRatio"] * (reverse + 1)
    backwards = [(name, c.dropped) for name, c in ((a_name, a), (b_name, b)) if c.dropped > limits["maxDropped"]]
    unread = [(name, c.unread) for name, c in ((a_name, a), (b_name, b)) if c.unread]
    if backwards or unread:
        entry["rule"] = "unreadable"
    elif one_way and coupled >= limits["minCoupled"]:
        entry["rule"] = "count"
    elif one_way and coupled >= limits["minShareCoupled"] and coupled >= limits["minShare"] * len(b.on):
        entry["rule"] = "share"
    elif tied >= limits["minTies"] and tied >= limits["minTieRatio"] * close:
        entry["rule"] = "ties"
    else:
        entry["rule"] = None
    entry["ok"] = entry["rule"] is None
    if entry["ok"]:
        entry["why"] = ""
    elif entry["rule"] == "unreadable":
        entry["why"] = "; ".join(
            [f"{name}'s file's times ran backwards: {n} events out of time order were dropped, more than maxDropped "
             f"({limits['maxDropped']}), so its contacts cannot be judged; not a bridge" for name, n in backwards] +
            [f"{name} has {n} lick file{'s' * (n > 1)} of at least one message's length with no readable Harp "
             f"message (noise, zeros or bad checksums), so its contacts cannot be judged; not a bridge"
             for name, n in unread])
    elif entry["rule"] == "ties":
        entry["why"] = (
            f"{tied} of {b_name}'s {len(b.on)} onsets started within {TIE_TICKS * TICK_S * 1e6:g} us of a {a_name} onset "
            f"({close} {(TIE_TICKS + 1) * TICK_S * 1e6:g} to {NEAR_TICKS * TICK_S * 1e6:g} us from one): one contact "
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
    """A run's verdict: `version` 1, `experiment` (its folder's name), `passed`, `limits` as judged, `dropped` (each
    detector's events left out as out of time order; over `maxDropped` its pairs are `unreadable`), `unread` (each
    detector's files with no message of any type; any makes its pairs `unreadable`) and `pairs` (judge's)."""
    pairs = judge(detectors, limits)
    names = sorted(detectors)
    return {"version": 1, "experiment": Path(experiment).name, "passed": all(p["ok"] for p in pairs),
            "limits": dict(limits), "dropped": {n: detectors[n].dropped for n in names},
            "unread": {n: detectors[n].unread for n in names}, "pairs": pairs}


def experiment_detectors(experiment: Path) -> dict[str, Contacts]:
    """Each `LicketySplit-*` folder of an experiment folder with a register-32 file, as its contacts."""
    found = {}
    for folder in sorted(Path(experiment).glob("LicketySplit-*")):
        files = sorted(folder.glob(f"{folder.name}_{REGISTER}_*.bin"))
        if files:
            found[folder.name] = read_contacts(files)
    return found
