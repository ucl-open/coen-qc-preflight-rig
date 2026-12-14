"""What the judge decided from, drawn: one PNG per judged device that has a recording (Pip, 14 Dec 2026), written into
the check's folder as `<device>.png` and named in its entry's `plot` as `checks/<Id>/<device>.png`, the path from the
record's folder (the checks folder sits beside it), for app-rig-control's Preflight page. The
microphone's burst (waveform, spectrogram, the ultrasound band), the speakers' recording (each slot's burst window,
heard or not, its level over the room's) and the projector's timing (the square drawn, the light read back, frames lit
while drawn black). A plot that cannot be drawn is said on stderr and leaves its entry without `plot`: the verdict
stands without it."""

import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import yaml  # noqa: E402

from coen_qc_preflight_rig import judge, microphone, projector_timing, speakers  # noqa: E402
from coen_qc_preflight_rig.rig import load  # noqa: E402

BACK, PANEL, TEXT, GRID = "#1e1f22", "#2b2d31", "#dcdcdc", "#44474d"
PASS, FAIL, LINE, MARK = "#4caf50", "#e05252", "#7aa7e0", "#e0b252"


def path_for(check: Path, device: str) -> Path:
    return Path(check) / f"{device}.png"


def plot_name(check: Path, device: str) -> str:
    """An entry's `plot`: the PNG from the record's folder, which holds checks\\<Id>\\."""
    return f"checks/{Path(check).name}/{device}.png"


def _figure(rows: int):
    fig, axes = plt.subplots(rows, 1, figsize=(9, 5), dpi=100, squeeze=False)
    fig.patch.set_facecolor(BACK)
    for ax in axes[:, 0]:
        ax.set_facecolor(PANEL)
        ax.tick_params(colors=TEXT, labelsize=8)
        for side in ax.spines.values():
            side.set_color(GRID)
        ax.xaxis.label.set_color(TEXT)
        ax.yaxis.label.set_color(TEXT)
        ax.grid(color=GRID, linewidth=0.5)
    return fig, list(axes[:, 0])


def _title(fig, entry: dict, name: str) -> None:
    verdict = "Pass" if entry["ok"] else "Fail"
    fig.suptitle(f"{name}: {verdict}", color=PASS if entry["ok"] else FAIL, fontsize=12, x=0.01, ha="left")
    if entry.get("why"):
        fig.text(0.01, 0.905, entry["why"][:160], color=TEXT, fontsize=8, ha="left")


def microphone_plot(entry: dict, check: Path, limits: dict):
    burst = judge.burst_path(check, entry["device"])
    if not burst.is_file():
        return None
    b = microphone.read(burst)
    fig, (wave_ax, spec_ax) = _figure(2)
    t = np.arange(b.samples.size) / b.rate
    wave_ax.plot(t, b.samples, color=LINE, linewidth=0.4)
    wave_ax.set_ylabel("Amplitude (16-Bit Steps)", fontsize=8)
    wave_ax.set_xlim(0, microphone.BURST_SECONDS)
    level = microphone.level_db(b)
    above = microphone.band_db(b) - microphone.floor_db()
    wave_ax.set_title(f"Burst Level {level:.1f} dB (Min {limits['minLevelDb']}); 24-40 kHz {above:.1f} dB Over Floor "
                      f"(Min {limits['minUltrasoundDb']})", color=TEXT, fontsize=9)
    if b.samples.size > 512:
        spec_ax.specgram(b.samples, NFFT=1024, Fs=b.rate, noverlap=512, cmap="magma")
    spec_ax.grid(False)
    lo, hi = microphone.ULTRASOUND
    for f in (lo, hi):
        spec_ax.axhline(f, color=MARK, linewidth=1, linestyle="--")
    spec_ax.set_xlim(0, microphone.BURST_SECONDS)
    spec_ax.set_ylabel("Frequency (Hz)", fontsize=8)
    spec_ax.set_xlabel("Time From the Check's Start (s)", fontsize=8)
    return fig


def speaker_plot(entry: dict, check: Path, limits: dict):
    wav = judge.speaker_path(check)
    if not wav.is_file():
        return None
    b = microphone.read(wav)
    band = tuple(limits["bandHz"])
    env = speakers.envelope(b.samples, b.rate, band)
    fig, (ax,) = _figure(1)
    t = np.arange(env.size) * speakers.FRAME_MS / 1000
    ax.plot(t, 10 * np.log10(env + 1e-12), color=LINE, linewidth=0.6)
    ax.set_xlabel("Time From the Check's Start (s)", fontsize=8)
    ax.set_ylabel(f"{band[0] / 1000:g}-{band[1] / 1000:g} kHz Level (dB)", fontsize=8)
    if "floorDb" in entry:
        ax.axhline(entry["floorDb"], color=GRID, linewidth=1, linestyle="--", label="Room Floor")
        ax.axhline(entry["floorDb"] + limits["minAboveFloorDb"], color=MARK, linewidth=1, linestyle="--",
                   label="Heard Threshold")
        ax.legend(loc="upper right", fontsize=7, facecolor=PANEL, labelcolor=TEXT, edgecolor=GRID)
    offset = entry.get("offsetMs", 0) / 1000
    for i, s in enumerate(entry.get("speakers") or []):
        start = offset + i * speakers.SLOT_MS / 1000
        ax.axvspan(start, start + speakers.BURST_MS / 1000, color=PASS if s["heard"] else FAIL, alpha=0.3)
        ax.text(start, 1.01, f"{s['speaker']}\n{s['aboveFloorDb']:.0f} dB", transform=ax.get_xaxis_transform(),
                color=PASS if s["heard"] else FAIL, fontsize=6, ha="left", va="bottom")
    heard = entry.get("speakers") or []
    end = offset + (len(heard) + 1) * speakers.SLOT_MS / 1000 if heard else t[-1] if t.size else 1
    ax.set_xlim(0, max(end, 0.1))
    return fig


def projector_plot(entry: dict, check: Path, rig) -> object:
    path = projector_timing.recording_path(check)
    if not path.is_file():
        return None
    rec = projector_timing.read(path)
    if not rec.frames:
        return None
    bit = projector_timing.photodiode_bit(rig)
    edges = projector_timing.rising_edges(rec.di, bit) if bit is not None else []
    timing = entry.get("timing") or {}
    delay_ms = (timing.get("light") or {}).get("medianMs")
    t0 = rec.frames[0][0]
    times = np.array([t for t, _, _ in rec.frames]) - t0
    white = np.array([w for _, _, w in rec.frames])
    fig, (ax,) = _figure(1)
    shift = (delay_ms or 0) / 1000
    ax.step(times + shift, white, where="post", color=LINE, linewidth=0.6,
            label="Square Drawn" + (f" (+{delay_ms:.1f} ms Render to Light)" if delay_ms is not None else ""))
    e = np.array(edges) - t0
    ax.vlines(e, 1.1, 1.4, color=TEXT, linewidth=0.4, label="Light Pulses (Photodiode)")
    if delay_ms is not None and e.size:
        # a pulse inside a frame drawn black, at the delay read back: the frames the screen did not show as drawn
        idx = np.searchsorted(times + shift, e, side="right") - 1
        wrong = e[(idx >= 0) & (white[np.clip(idx, 0, len(white) - 1)] == 0)]
        ax.vlines(wrong, 1.1, 1.4, color=FAIL, linewidth=0.8, label=f"Lit While Drawn Black ({wrong.size})")
    pd = timing.get("photodiode") or {}
    if "matched" in pd:
        ax.set_title(f"Photodiode Matched {pd['matched']} of {pd['samples']} Samples; Slips {pd.get('slips', 0)}",
                     color=TEXT, fontsize=9)
    ax.set_yticks([0, 1])
    ax.set_yticklabels(["Black", "White"])
    ax.set_ylim(-0.1, 1.6)
    ax.set_xlabel("Time From the Pattern's First Frame (s)", fontsize=8)
    ax.legend(loc="lower right", fontsize=7, facecolor=PANEL, labelcolor=TEXT, edgecolor=GRID)
    return fig


def draw(record: dict, rig_yml: Path, check: Path, thresholds: Path) -> None:
    """Each of the record's entries with a recording gets its PNG in the check's folder and `plot`, its path from the
    record's folder."""
    limits = yaml.safe_load(Path(thresholds).read_text(encoding="utf-8")) or {}
    rig = load(rig_yml)
    for entry in record["devices"]:
        name = entry["device"]
        try:
            if name.startswith("Microphone-"):
                fig = microphone_plot(entry, check, limits["microphone"])
            elif name == "SpeakerArray":
                fig = speaker_plot(entry, check, limits["speakerArray"])
            elif name == "Projector":
                fig = projector_plot(entry, check, rig)
            else:
                continue
            if fig is None:
                continue
            _title(fig, entry, name)
            fig.tight_layout(rect=(0, 0, 1, 0.9))
            png = path_for(check, name)
            fig.savefig(png, facecolor=BACK)
            plt.close(fig)
            entry["plot"] = plot_name(check, name)
        except Exception as error:  # a plot never blocks the record: its entry stands without one
            plt.close("all")
            print(f"preflight: no plot for {name}: {error}", file=sys.stderr)
