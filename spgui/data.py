"""Data layer: loading networks and turning them into plottable traces.

Nothing in here depends on Qt, so it can be tested or scripted headless.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

import numpy as np
import skrf as rf

# --------------------------------------------------------------------------
# Constants
# --------------------------------------------------------------------------

FREQ_UNITS = {"Hz": 1.0, "kHz": 1e3, "MHz": 1e6, "GHz": 1e9}

REPRESENTATIONS = ["S", "Z", "Y", "Mixed-mode S"]

# Plot type -> (y-axis label, kind)
#   kind "rect"  : x = frequency, y = real-valued quantity
#   kind "smith" : Smith chart (complex reflection)
#   kind "polar" : polar axes (complex)
#   kind "time"  : x = time
PLOT_TYPES = {
    "Magnitude (dB)": ("Magnitude (dB)", "rect"),
    "Magnitude (linear)": ("Magnitude", "rect"),
    "Phase (deg)": ("Phase (deg)", "rect"),
    "Phase unwrapped (deg)": ("Phase (deg)", "rect"),
    "Group delay": ("Group delay (ns)", "rect"),
    "Real": ("Real part", "rect"),
    "Imaginary": ("Imaginary part", "rect"),
    "Real + Imaginary": ("Value", "rect"),
    "VSWR": ("VSWR", "rect"),
    "Smith chart": ("", "smith"),
    "Polar": ("", "polar"),
    "Time domain impulse": ("Amplitude", "time"),
    "Time domain step": ("Amplitude", "time"),
    "Time domain impulse (dB)": ("Amplitude (dB)", "time"),
}

TIME_WINDOWS = ["hamming", "hann", "blackman", "kaiser", "boxcar"]

MIXED_PAIRINGS = {
    "1-2, 3-4, ... (adjacent, skrf default)": "adjacent",
    "1-(N/2+1), 2-(N/2+2), ...": "split",
}


# --------------------------------------------------------------------------
# Loaded file wrapper
# --------------------------------------------------------------------------

@dataclass
class LoadedNetwork:
    path: str
    network: rf.Network
    name: str = ""
    enabled: bool = True

    def __post_init__(self):
        if not self.name:
            self.name = os.path.basename(self.path)

    @property
    def nports(self) -> int:
        return self.network.nports


def load_network(path: str) -> LoadedNetwork:
    """Load any Touchstone (*.sNp / *.ts) file."""
    ntwk = rf.Network(path)
    return LoadedNetwork(path=path, network=ntwk)


def network_summary(ln: LoadedNetwork) -> str:
    n = ln.network
    f = n.frequency.f
    lines = [
        f"File: {ln.path}",
        f"Ports: {n.nports}",
        f"Points: {len(f)}",
        f"Start: {_fmt_freq(f[0])}",
        f"Stop:  {_fmt_freq(f[-1])}",
    ]
    if len(f) > 1:
        df = np.diff(f)
        uniform = np.allclose(df, df[0], rtol=1e-6)
        lines.append(f"Spacing: {'uniform, ' + _fmt_freq(df[0]) if uniform else 'non-uniform'}")
    z0 = np.unique(np.round(n.z0, 6))
    lines.append(f"Z0: {', '.join(_fmt_complex(z) for z in z0[:4])}{' ...' if len(z0) > 4 else ''} Ω")
    for label, fn in (
        ("Reciprocal", "is_reciprocal"),
        ("Passive", "is_passive"),
        ("Lossless", "is_lossless"),
        ("Symmetric", "is_symmetric"),
    ):
        try:
            lines.append(f"{label}: {'yes' if getattr(n, fn)() else 'no'}")
        except Exception:  # noqa: BLE001 - not defined for every port count
            pass
    if n.comments:
        lines.append("")
        lines.append("Comments:")
        lines.append(n.comments.strip())
    return "\n".join(lines)


def _fmt_freq(f: float) -> str:
    for unit in ("GHz", "MHz", "kHz"):
        if abs(f) >= FREQ_UNITS[unit]:
            return f"{f / FREQ_UNITS[unit]:.6g} {unit}"
    return f"{f:.6g} Hz"


def _fmt_complex(z) -> str:
    z = complex(z)
    return f"{z.real:g}" if abs(z.imag) < 1e-12 else f"{z.real:g}{z.imag:+g}j"


# --------------------------------------------------------------------------
# Parameter representations
# --------------------------------------------------------------------------

def param_labels(rep: str, nports: int) -> list[list[str]]:
    """Return an nports x nports grid of parameter names."""
    if rep == "Mixed-mode S" and nports % 2 == 0:
        p = nports // 2
        modes = ["D"] * p + ["C"] * p
        idx = list(range(1, p + 1)) * 2
        return [[f"S{modes[i]}{modes[j]}{idx[i]}{idx[j]}" for j in range(nports)] for i in range(nports)]
    letter = rep[0]
    sep = "_" if nports >= 10 else ""
    return [[f"{letter}{i + 1}{sep}{j + 1}" for j in range(nports)] for i in range(nports)]


def representation_matrix(ntwk: rf.Network, rep: str, pairing: str = "adjacent") -> np.ndarray:
    """Return the complex (nfreq, n, n) matrix for the chosen representation."""
    if rep == "S":
        return ntwk.s
    if rep == "Z":
        return ntwk.z
    if rep == "Y":
        return ntwk.y
    if rep == "Mixed-mode S":
        n = ntwk.nports
        if n % 2:
            raise ValueError(f"Mixed-mode needs an even port count ({ntwk.name} has {n}).")
        p = n // 2
        nt = ntwk.copy()
        if pairing == "split":
            # skrf.se2gmm pairs adjacent ports (0,1), (2,3)...; reorder so the
            # user's (1, p+1), (2, p+2)... pairs end up adjacent.
            order = [v for k in range(p) for v in (k, k + p)]
            nt.renumber(order, list(range(n)))
        nt.se2gmm(p=p)
        return nt.s
    raise ValueError(f"Unknown representation {rep}")


# --------------------------------------------------------------------------
# Traces
# --------------------------------------------------------------------------

@dataclass
class Trace:
    key: str              # stable id used to remember per-trace styling
    label: str
    x: np.ndarray
    y: np.ndarray         # real values, or complex for smith/polar
    file: str
    param: str
    i: int
    j: int
    part: str = ""        # e.g. "re"/"im" for Real + Imaginary
    extra: dict = field(default_factory=dict)


def _group_delay(f: np.ndarray, x: np.ndarray) -> np.ndarray:
    if len(f) < 2:
        return np.zeros_like(f)
    phase = np.unwrap(np.angle(x))
    return -np.gradient(phase, 2 * np.pi * f)


def time_domain(f: np.ndarray, x: np.ndarray, kind: str, window: str = "hamming",
                pad: int = 0, dc_kind: str = "linear"):
    """Impulse/step response of a single complex trace. Returns (t [s], y)."""
    nt = rf.Network(frequency=rf.Frequency.from_f(f, unit="Hz"), s=x.reshape(-1, 1, 1))
    if f[0] > 0:
        nt = nt.extrapolate_to_dc(kind=dc_kind)
    win = ("kaiser", 6) if window == "kaiser" else window
    if kind == "step":
        t, y = nt.step_response(window=win, pad=pad)
    else:
        t, y = nt.impulse_response(window=win, pad=pad)
    return np.asarray(t), np.real(np.asarray(y)).ravel()


def build_traces(
    networks: list[LoadedNetwork],
    selected: set[tuple[int, int]],
    plot_type: str,
    rep: str = "S",
    freq_unit: str = "GHz",
    fmin: float | None = None,
    fmax: float | None = None,
    pairing: str = "adjacent",
    td_window: str = "hamming",
    td_pad: int = 0,
    smoothing: int = 1,
) -> tuple[list[Trace], list[str]]:
    """Compute every trace to draw. Returns (traces, warnings)."""
    traces: list[Trace] = []
    warnings: list[str] = []
    scale = FREQ_UNITS[freq_unit]
    kind = PLOT_TYPES[plot_type][1]

    for ln in networks:
        if not ln.enabled:
            continue
        ntwk = ln.network
        try:
            m = representation_matrix(ntwk, rep, pairing)
        except Exception as exc:  # noqa: BLE001
            warnings.append(str(exc))
            continue
        f = ntwk.frequency.f
        mask = np.ones_like(f, dtype=bool)
        if fmin is not None:
            mask &= f >= fmin * scale
        if fmax is not None:
            mask &= f <= fmax * scale
        if mask.sum() < 2 and kind == "time":
            warnings.append(f"{ln.name}: not enough points in range for time domain.")
            continue
        labels = param_labels(rep, ntwk.nports)

        for (i, j) in sorted(selected):
            if i >= ntwk.nports or j >= ntwk.nports:
                continue
            x = m[mask, i, j]
            fx = f[mask]
            pname = labels[i][j]
            base_key = f"{ln.path}|{rep}|{pname}"
            base_label = f"{ln.name}: {pname}" if len(networks) > 1 else pname

            def add(y, part="", xvals=None, lbl=None):
                traces.append(Trace(
                    key=base_key + (f"|{part}" if part else ""),
                    label=lbl or base_label,
                    x=(fx / scale) if xvals is None else xvals,
                    y=y, file=ln.name, param=pname, i=i, j=j, part=part,
                ))

            with np.errstate(divide="ignore", invalid="ignore"):
                if plot_type == "Magnitude (dB)":
                    add(_smooth(20 * np.log10(np.abs(x)), smoothing))
                elif plot_type == "Magnitude (linear)":
                    add(_smooth(np.abs(x), smoothing))
                elif plot_type == "Phase (deg)":
                    add(np.degrees(np.angle(x)))
                elif plot_type == "Phase unwrapped (deg)":
                    add(np.degrees(np.unwrap(np.angle(x))))
                elif plot_type == "Group delay":
                    add(_smooth(_group_delay(fx, x) * 1e9, smoothing))
                elif plot_type == "Real":
                    add(_smooth(x.real, smoothing))
                elif plot_type == "Imaginary":
                    add(_smooth(x.imag, smoothing))
                elif plot_type == "Real + Imaginary":
                    add(_smooth(x.real, smoothing), "re", lbl=base_label + " (re)")
                    add(_smooth(x.imag, smoothing), "im", lbl=base_label + " (im)")
                elif plot_type == "VSWR":
                    mag = np.abs(x)
                    add(_smooth((1 + mag) / (1 - mag), smoothing))
                elif kind in ("smith", "polar"):
                    add(x)
                elif kind == "time":
                    try:
                        tkind = "step" if "step" in plot_type else "impulse"
                        t, y = time_domain(fx, x, tkind, td_window, td_pad)
                        if plot_type.endswith("(dB)"):
                            y = 20 * np.log10(np.abs(y) + 1e-30)
                        add(y, xvals=t * 1e9)
                    except Exception as exc:  # noqa: BLE001
                        warnings.append(f"{ln.name} {pname}: time domain failed ({exc}).")
    return traces, warnings


def _smooth(y: np.ndarray, n: int) -> np.ndarray:
    """Centered moving-average smoothing (n points; 1 = off)."""
    if n <= 1 or len(y) < n:
        return y
    kernel = np.ones(n) / n
    pad = n // 2
    yp = np.pad(y, (pad, n - 1 - pad), mode="edge")
    return np.convolve(yp, kernel, mode="valid")


def value_at(trace: Trace, xq: float):
    """Interpolate a trace at x (in the trace's x units)."""
    x = trace.x
    if np.iscomplexobj(trace.y):
        return np.interp(xq, x, trace.y.real) + 1j * np.interp(xq, x, trace.y.imag)
    return float(np.interp(xq, x, trace.y))


def export_traces_csv(path: str, traces: list[Trace], x_label: str) -> None:
    """Write traces to CSV; one x/y column pair per trace (lengths can differ)."""
    import csv

    cols = []
    header = []
    for t in traces:
        if np.iscomplexobj(t.y):
            cols += [t.x, t.y.real, t.y.imag]
            header += [f"{t.label} {x_label}", f"{t.label} re", f"{t.label} im"]
        else:
            cols += [t.x, t.y]
            header += [f"{t.label} {x_label}", t.label]
    n = max((len(c) for c in cols), default=0)
    # utf-8-sig: portable across OSes (Windows defaults to cp1252) and lets
    # Excel detect UTF-8 so names with Ω, µ etc. display correctly.
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        for r in range(n):
            w.writerow([repr(float(c[r])) if r < len(c) else "" for c in cols])
