"""Which speakers the microphone heard (Pip, 13 Dec 2026: timed slots, the microphone decides, failures named).

At each check of SpeakerArray, SpeakerTest in src\\dome.bonsai sends the mixer one test sound per rig.yml speaker, in
rig.yml's order, queued back to back on the sound card's clock: each a SLOT_MS slot that starts with a BURST_MS tone at
TONE_HZ on that speaker's channel alone. SpeakerRecording writes the microphone from the check's start for
record_seconds(speakers) as the check's SpeakerArray.wav. The first slot
starts in the recording a little after its start (the sound card's output and the microphone's buffers): that offset
is found over a whole slot period (0 to SLOT_MS, so a delay past thresholds.yml's maxLatencyMs is measured, never
folded into the next slot) as the one that puts the most of the band's energy in the burst windows; the judge fails an
offset over maxLatencyMs with its delay, naming no speaker (review, 13 Dec 2026: at 250 ms the old search, capped at
maxLatencyMs, heard all silent, and at 300 ms took each slot for its neighbour). The room's floor is the band's level in the quiet last
QUIET_MS of each slot, just before the next burst (their median), and a speaker is heard when its burst window is
minAboveFloorDb over it. The schedule's numbers are the workflow's, held equal to its nodes by tests/test_workflow.py.
"""

from dataclasses import dataclass

import numpy as np

SLOT_MS = 300  # each speaker's slot: its burst, then quiet
BURST_MS = 100  # the tone at each slot's start (SpeakerTest's first FunctionGenerator, at 48 kHz)
TONE_HZ = 8000  # inside the dome speakers' equalised band (the background noise's 1.5-24 kHz) and the UltraMic's
QUIET_MS = 100  # each slot's last part, the room's floor before the next burst
LATENCY_ALLOWED_MS = 180  # thresholds.yml's maxLatencyMs, which SpeakerRecording's length adds to the slots
FRAME_MS = 5  # the envelope's step
SAME = 0.9  # a whole slot late is taken only when the bursts at no delay are under this share of its energy


@dataclass(frozen=True)
class Heard:
    offset_ms: float  # where the first slot starts in the recording
    floor_db: float  # the room's band level, the quiet windows' median
    above_db: list[float]  # each slot's burst window over the floor, in rig.yml's speaker order


def _db(power: float) -> float:
    """A plain float: numpy's would make `heard` a numpy bool and its count an int64, which the record's JSON refuses
    (BLUE-OPTO-2, 13 Dec 2026: no pass record written)."""
    return float(10 * np.log10(power + 1e-12))


def envelope(samples: np.ndarray, rate: int, band: tuple[float, float]) -> np.ndarray:
    """The band's power in each FRAME_MS frame (Hann-windowed), in 16-bit steps squared."""
    hop = round(rate * FRAME_MS / 1000)
    n = samples.size // hop
    if n == 0:
        return np.zeros(0)
    frames = samples[:n * hop].reshape(n, hop) * np.hanning(hop)
    f = np.fft.rfftfreq(hop, 1 / rate)
    inside = (f >= band[0]) & (f <= band[1])
    return (np.abs(np.fft.rfft(frames, axis=1)[:, inside]) ** 2).sum(axis=1)


def needed_seconds(count: int) -> float:
    """The recording that holds `count` slots however late within the slot period searched."""
    return (SLOT_MS + count * SLOT_MS) / 1000


def record_seconds(count: int) -> float:
    """SpeakerRecording's length for `count` speakers: the slots however late, and the latency allowed (its
    SpeakerRecordingTime, (count + 1) x 0.3 + 0.18 s)."""
    return needed_seconds(count) + LATENCY_ALLOWED_MS / 1000


def hear(samples: np.ndarray, rate: int, count: int, band: tuple[float, float]) -> Heard | None:
    """Each of `count` slots' burst level over the room's floor, at the offset found from 0 to SLOT_MS; None when the
    recording is too short for them. A whole slot late and no delay see the same bursts but one when the first speaker
    is silent or the last unheard: no delay is taken unless a slot late holds clearly more (SAME), so a silent first
    speaker is never read as a delay (either way the check fails)."""
    env = envelope(samples, rate, band)
    slot, burst, quiet = SLOT_MS // FRAME_MS, BURST_MS // FRAME_MS, QUIET_MS // FRAME_MS
    latest = slot
    if count < 1 or env.size < latest + count * slot:
        return None
    starts = np.arange(count) * slot
    sums = np.concatenate([[0.0], np.cumsum(env)])

    def means(at: np.ndarray, length: int) -> np.ndarray:
        return (sums[at + length] - sums[at]) / length

    energy = [means(starts + o, burst).sum() for o in range(latest + 1)]
    offset = int(np.argmax(energy))
    if offset == slot and energy[0] >= SAME * energy[slot]:
        offset = 0
    floor = float(np.median(means(starts + offset + slot - quiet, quiet)))
    above = [_db(float(level)) - _db(floor) for level in means(starts + offset, burst)]
    return Heard(offset * FRAME_MS, _db(floor), above)
