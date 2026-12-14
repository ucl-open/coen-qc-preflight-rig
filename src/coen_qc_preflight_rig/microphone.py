"""A microphone's preflight burst (the WAV the workflow writes into the check's folder): its format, its level and its
ultrasound, each against the 16-bit rounding floor.

The band method is the rig tests' (`K:\\scratch\\rig-tests-2026-12-02\\ultramic-node\\wavbands.py`: mean power of the
Hann-windowed 8192-sample segments' bins in a band, in dB of 16-bit steps), so the numbers compare with theirs.
"""

import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np

SEGMENT = 8192
BURST_SECONDS = 2  # MicrophoneBurst's length in src\dome.bonsai (PT2S)
ULTRASOUND = (24000, 40000)  # Hz: above anything a 48 kHz capture can hold


@dataclass(frozen=True)
class Burst:
    rate: int
    channels: int
    bits: int
    samples: np.ndarray  # the first channel, in 16-bit steps


def read(path: Path) -> Burst:
    with wave.open(str(path), "rb") as w:
        rate, channels, width = w.getframerate(), w.getnchannels(), w.getsampwidth()
        data = w.readframes(w.getnframes())
    samples = np.frombuffer(data, "<i2")[::channels].astype(float) if width == 2 else np.zeros(0)
    return Burst(rate, channels, 8 * width, samples)


def _db(power: float) -> float:
    return 10 * np.log10(power + 1e-12)


def floor_db() -> float:
    """A band's level when the audio holds nothing but rounding to whole 16-bit steps: white noise of variance 1/12 a
    sample, so each Hann bin's mean power is sum(hann**2) / 12 (24.1 dB). A resampled capture with dither sits a
    little above it (G1's shared-path recording, 2 Dec 2026: 28.3 dB)."""
    return _db(float(np.sum(np.hanning(SEGMENT) ** 2)) / 12)


def level_db(burst: Burst) -> float:
    """The burst's level about its mean, in dB above the rounding's (variance 1/12): -120 for digital silence."""
    return _db(float(np.var(burst.samples))) - _db(1 / 12) if burst.samples.size else _db(0)


def band_db(burst: Burst, band: tuple[int, int] = ULTRASOUND) -> float:
    """Mean power of the bins in band over the burst's Hann segments, in dB of 16-bit steps."""
    x, window = burst.samples, np.hanning(SEGMENT)
    segments = [x[k:k + SEGMENT] * window for k in range(0, x.size - SEGMENT + 1, SEGMENT)]
    if not segments:
        return _db(0)
    power = np.mean(np.abs(np.fft.rfft(segments, axis=1)) ** 2, axis=0)
    f = np.fft.rfftfreq(SEGMENT, 1 / burst.rate)
    inside = (f >= band[0]) & (f < band[1])
    return _db(float(power[inside].mean())) if inside.any() else _db(0)
