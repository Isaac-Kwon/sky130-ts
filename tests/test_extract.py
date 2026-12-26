"""Parameter extraction on curves whose parameters are known. No simulator needed."""
import numpy as np
import pytest

from muxts import extract

VT, BETA, N, UT, W, L = 0.6, 2e-3, 1.4, 0.02585, 5.0, 1.0
VGS = np.arange(91) * 0.02


def square_law(vgs, vds, dibl=0.0, theta=0.0):
    """EKV model: the same Vt from weak to strong inversion, swing N·UT·ln 10."""
    vt = VT - dibl * (vds - extract.VLIN)
    f = lambda v: np.log1p(np.exp(v / (2 * UT))) ** 2
    ov = (vgs - vt) / N
    return 2 * N * BETA * UT**2 * (f(ov) - f(ov - vds)) / (1 + theta * np.maximum(vgs - vt, 0))


def curves(**kw):
    vds = np.arange(37) * 0.05
    return extract.FetCurves(VGS, square_law(VGS, extract.VLIN, **kw), np.full(91, extract.VLIN),
                             square_law(VGS, 1.8, **kw), np.full(91, 1.8), vds, square_law(1.8, vds, **kw))


def test_known_fet():
    p = extract.fet(curves(dibl=0.03), W, L)
    assert p["swing"] == pytest.approx(N * UT * np.log(10), rel=0.05)
    # At 50 mV the drain also takes current, which reads as a few mV/V with no DIBL at all
    assert p["dibl"] - extract.fet(curves(), W, L)["dibl"] == pytest.approx(0.03, rel=0.02)
    assert p["ron"] == pytest.approx(extract.VLIN / square_law(1.8, extract.VLIN), rel=1e-6)
    assert p["vt_gm"] == pytest.approx(VT, abs=0.03)


def test_tangent_ignores_sagging_drain_bias():
    """A drain bias that falls as the current rises must not move Vt or gm."""
    good = extract.peak_gm(VGS, square_law(VGS, extract.VLIN, theta=0.3), np.full(91, extract.VLIN))
    vds = extract.VLIN - 0.01 * VGS / 1.8
    got = extract.peak_gm(VGS, square_law(VGS, vds, theta=0.3), vds)
    assert got[1] == pytest.approx(good[1], abs=1e-3)
    assert got[0] == pytest.approx(good[0], rel=1e-2)


def test_leakage_hides_subthreshold():
    c = curves()
    leaky = extract.FetCurves(c.vgs, c.lin + 1e-7, c.lin_vds, c.sat + 1e-7, c.sat_vds, c.vds, c.out)
    assert np.isnan(extract.fet(leaky, W, L)["swing"])


def test_resistance_removes_offset_and_voltage_coefficient():
    v = np.linspace(0, 1.8, 7)
    assert extract.resistance(v, v / 1e4 * (1 + 0.008 * v) + 1e-7) == pytest.approx(1e4, rel=1e-6)


def test_length_series():
    l = np.array([10, 20, 40, 80.0])
    assert extract.length_series(l, 390 * l / 0.35 + 600, 0.35) == pytest.approx((390, 600))
