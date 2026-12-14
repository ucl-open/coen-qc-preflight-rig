"""Each check's recordings in reduced form, kept for good beside the full ones (plan v9 Stage H; Pip, 14 Dec 2026:
"Probably can keep in very reduced form"): the speakers' recording at 24 kHz (`SpeakerArray-24k.wav`; the bursts are
measured in 7-9 kHz) and each microphone's burst, its first second, at 96 kHz (`<device>-96k.wav`,
Microphone-UltraMic-96k.wav; its ultrasound is measured in 24-40 kHz), 16-bit mono, so the judge's measures can be run
again on them once app-rig-control has pruned the full WAVs of a passed check. Written by the judge after it judges.

The resampler is the conventional polyphase one (scipy.signal.resample_poly's: a Kaiser-windowed sinc, beta 5, 10 taps
a side per rate step, cutting at the lower Nyquist), in numpy alone, as scipy is no dependency here.
"""

import wave
from math import gcd
from pathlib import Path

import numpy as np

from coen_qc_preflight_rig import microphone

SPEAKERS_RATE = 24000
MICROPHONE_RATE = 96000
MICROPHONE_SECONDS = 1


def speakers_path(check: Path) -> Path:
    return Path(check) / f"SpeakerArray-{SPEAKERS_RATE // 1000}k.wav"


def microphone_path(check: Path, device: str) -> Path:
    return Path(check) / f"{device}-{MICROPHONE_RATE // 1000}k.wav"


def resample(x: np.ndarray, rate: int, to: int) -> np.ndarray:
    """x at `rate` as at `to`, low-passed below the lower Nyquist, as scipy.signal.resample_poly(x, up, down) gives it."""
    g = gcd(rate, to)
    up, down = to // g, rate // g
    if up == down:
        return np.asarray(x, float)
    step = max(up, down)
    half = 10 * step
    n = np.arange(-half, half + 1)
    h = np.sinc(n / step) * np.kaiser(2 * half + 1, 5.0)
    h *= up / h.sum()
    x = np.asarray(x, float)
    count = -(-x.size * up // down)
    # Output k sits at k * down on the upsampled grid; the taps that meet input samples are every up-th from its phase.
    at = np.arange(count) * down + half
    first, phase = at // up, at % up
    taps = -(-(2 * half + 1) // up)
    padded = np.concatenate([np.zeros(taps), x, np.zeros(taps)])
    hp = np.concatenate([h, np.zeros(up * taps)])
    y = np.zeros(count)
    for j in range(taps):
        y += hp[phase + j * up] * padded[first - j + taps]
    return y


def write(path: Path, samples: np.ndarray, rate: int) -> Path:
    """16-bit mono, through a temporary file, so a reader never sees half of it."""
    tmp = Path(path).with_suffix(".tmp")
    with wave.open(str(tmp), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(rate)
        w.writeframes(np.clip(np.round(samples), -32768, 32767).astype("<i2").tobytes())
    tmp.replace(path)
    return Path(path)


def _read(path: Path) -> microphone.Burst | None:
    """The recording when it is there as 16-bit mono, else None: one that is not is failed by the judge as it is."""
    try:
        b = microphone.read(path)
    except (OSError, wave.Error, EOFError):
        return None
    return b if (b.channels, b.bits) == (1, 16) and b.samples.size else None


def write_all(check: Path, speakers: Path, bursts: dict[str, Path]) -> list[Path]:
    """The reduced copies of the check's recordings that are there: the speakers' recording (`speakers`) and each
    microphone's burst (`bursts`, {device: its WAV}). The files written."""
    written = []
    if (b := _read(speakers)) is not None:
        written.append(write(speakers_path(check), resample(b.samples, b.rate, SPEAKERS_RATE), SPEAKERS_RATE))
    for device, wav in bursts.items():
        if (b := _read(wav)) is not None:
            first = b.samples[: MICROPHONE_SECONDS * b.rate]
            written.append(write(microphone_path(check, device), resample(first, b.rate, MICROPHONE_RATE), MICROPHONE_RATE))
    return written
