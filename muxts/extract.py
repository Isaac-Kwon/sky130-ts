"""DC parameters from current-voltage curves. Nothing here knows about SPICE or the
multiplexer, so the same functions serve simulated and measured data.

All voltages are magnitudes seen by the device: |VGS|, |VDS|. Currents are magnitudes too.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

ICC = 100e-9  # A per W/L, the current that defines the constant-current Vt
VLIN = 0.05   # V, drain bias of the linear sweep
GM_POINTS = 13  # points in each slope fit; at 0.02 V per step it lowers the peak by up to 0.4 %
GDS_SPAN = 0.6  # V, the top of the output curve whose mean slope is gds


@dataclass(frozen=True)
class FetCurves:
    """lin and sat are ID-VGS at a low and at the full VDS, out is ID-VDS at the full VGS.
    vds holds the drain bias at every point of a sweep, since it is not always constant."""
    vgs: np.ndarray
    lin: np.ndarray
    lin_vds: np.ndarray
    sat: np.ndarray
    sat_vds: np.ndarray
    vds: np.ndarray
    out: np.ndarray


def _crossing(x: np.ndarray, i: np.ndarray, level: float) -> float:
    """Gate voltage at which a current passes level for the last time on the way up,
    interpolated on a log scale. NaN if it never does."""
    k = np.flatnonzero((i[:-1] < level) & (i[1:] >= level))
    if not len(k):
        return float("nan")
    k = k[-1]
    if i[k] <= 0:
        return float("nan")
    f = np.log(level / i[k]) / np.log(i[k + 1] / i[k])
    return float(x[k] + f * (x[k + 1] - x[k]))


def peak_gm(vgs: np.ndarray, i: np.ndarray, vds: np.ndarray) -> tuple[float, float]:
    """Peak of d(ID/VDS)/dVGS in A/V² and the Vt where the tangent there meets zero.
    Dividing by VDS first removes the effect of a drain bias that sags during the sweep.
    The slope comes from a cubic over GM_POINTS points. A plain difference of neighbours
    finds the noisiest point rather than the peak: 0.05 % noise then moves Vt by over 20 mV."""
    g = i / vds
    half, step = GM_POINTS // 2, float(vgs[1] - vgs[0])
    x = step * np.arange(-half, half + 1)
    fit = np.linalg.pinv(np.vander(x, 4, increasing=True))     # least squares cubic
    near = np.lib.stride_tricks.sliding_window_view(g, len(x))
    value, slope = near @ fit[0], near @ fit[1]
    k = min(max(int(slope.argmax()), 1), len(slope) - 2)
    a, b, c = slope[k - 1:k + 2]                               # parabola through the top
    f = 0.5 * (a - c) / (a - 2 * b + c) if a - 2 * b + c < 0 else 0.0
    f = min(max(f, -1.0), 1.0)
    at, gm = vgs[k + half] + f * step, b - 0.25 * (a - c) * f
    return float(gm), float(at - np.interp(at, vgs[half:-half], value) / gm - np.interp(at, vgs, vds) / 2)


def swing(vgs: np.ndarray, i: np.ndarray, icc: float) -> float:
    """Subthreshold swing in V per decade, fitted from 1 % to 10 % of the threshold current.
    The window matters: the SKY130 PMOS models bend there, so their swing nearly doubles
    between 0.01 % and 1 % of the threshold current. NaN if the decade is not all there."""
    a, b = (_crossing(vgs, i, f * icc) for f in (0.01, 0.1))
    k = np.flatnonzero((vgs >= a) & (vgs <= b))
    if len(k) < 3 or (i[k] <= 0).any():
        return float("nan")
    return float(1 / np.polyfit(vgs[k], np.log10(i[k]), 1)[0])


def fet(c: FetCurves, w: float, l: float) -> dict[str, float]:
    icc = ICC * w / l
    gm, vt = peak_gm(c.vgs, c.lin, c.lin_vds)
    lin, sat = (_crossing(c.vgs, i, icc) for i in (c.lin, c.sat))
    end = c.vds >= c.vds.max() - GDS_SPAN - 0.01
    return {
        "vt_gm": vt, "vt_cc": lin, "vt_sat": sat,
        "dibl": (lin - sat) / float(np.mean(c.sat_vds) - np.mean(c.lin_vds)),
        "swing": swing(c.vgs, c.lin, icc),
        "beta": gm,
        "ron": float(c.lin_vds[-1] / c.lin[-1]),
        "ion": float(c.sat[-1]), "ioff": float(c.sat[0]),
        "gds": float(np.polyfit(c.vds[end], c.out[end], 1)[0]),
    }


def resistance(v: np.ndarray, i: np.ndarray) -> float:
    """Resistance at zero bias. The offset of the fitted curve absorbs a constant leakage
    and its bend the voltage coefficient, which makes V/I at 1.8 V read about 1 % low."""
    return float(1 / np.polyfit(v, i, 2)[1])


def length_series(l: np.ndarray, r: np.ndarray, w: float) -> tuple[float, float]:
    """Sheet resistance in ohm per square and the resistance of both ends together in ohm.
    Weighted by 1/R, because reading errors are relative."""
    slope, end = np.polyfit(l, r, 1, w=1 / np.asarray(r))
    return float(slope * w), float(end)
