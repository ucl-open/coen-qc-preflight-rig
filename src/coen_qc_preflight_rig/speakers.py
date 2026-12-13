"""Which speakers the microphone heard (Pip, 13 Dec 2026: timed slots, the microphone decides, failures named).

From Go, SpeakerTest in src\\dome.bonsai sends the mixer one test sound per rig.yml speaker, in rig.yml's order, queued
back to back on the sound card's clock: each a SLOT_MS slot that starts with a BURST_MS tone at TONE_HZ on that speaker's
channel alone. SpeakerRecording writes the microphone from Go for RECORD_SECONDS beside the raw rows. The first slot
starts in the recording a little after its start (the sound card's output and the microphone's buffers): that offset
is found, within thresholds.yml's maxLatencyMs (under a slot, so a slot is never taken for its neighbour), as the one
that puts the most of the band's energy in the burst windows. The room's floor is the band's level in the quiet last
QUIET_MS of each slot, just before the next burst (their median), and a speaker is heard when its burst window is
minAboveFloorDb over it. The schedule's numbers are the workflow's, held equal to its nodes by tests/test_workflow.py.
"""

from dataclasses import dataclass

import numpy as np

SLOT_MS = 300  # each speaker's slot: its burst, then quiet
BURST_MS = 100  # the tone at each slot's start (SpeakerTest's first FunctionGenerator, at 48 kHz)
TONE_HZ = 8000  # inside the dome speakers' equalised band (the background noise's 1.5-24 kHz) and the UltraMic's
QUIET_MS = 100  # each slot's last part, the room's floor before the next burst
RECORD_SECONDS = 12  # SpeakerRecording's length from Go: 31 speakers (a 32-channel card less its sync) and the latency
FRAME_MS = 5  # the envelope's step


@dataclass(frozen=True)
class Heard:
    offset_ms: float  # where the first slot starts in the recording
    floor_db: float  # the room's band level, the quiet windows' median
    above_db: list[float]  # each slot's burst window over the floor, in rig.yml's speaker order


def _db(power: float) -> float:
    return 10 * np.log10(power + 1e-12)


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


def needed_seconds(count: int, max_latency_ms: float) -> float:
    """The recording that holds `count` slots however late within the latency allowed."""
    return (max_latency_ms + count * SLOT_MS) / 1000


def hear(samples: np.ndarray, rate: int, count: int, band: tuple[float, float], max_latency_ms: float) -> Heard | None:
    """Each of `count` slots' burst level over the room's floor; None when the recording is too short for them."""
    env = envelope(samples, rate, band)
    slot, burst, quiet = SLOT_MS // FRAME_MS, BURST_MS // FRAME_MS, QUIET_MS // FRAME_MS
    latest = int(max_latency_ms // FRAME_MS)
    if count < 1 or env.size < latest + count * slot:
        return None
    starts = np.arange(count) * slot
    sums = np.concatenate([[0.0], np.cumsum(env)])

    def means(at: np.ndarray, length: int) -> np.ndarray:
        return (sums[at + length] - sums[at]) / length

    offset = max(range(latest + 1), key=lambda o: means(starts + o, burst).sum())
    floor = float(np.median(means(starts + offset + slot - quiet, quiet)))
    above = [_db(float(level)) - _db(floor) for level in means(starts + offset, burst)]
    return Heard(offset * FRAME_MS, _db(floor), above)
