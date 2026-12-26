"""L0: the only module that knows PDK model names, size limits and voltage limits.

Voltage limits are the ranges for which the PDK documents its SPICE models as
valid (skywater-pdk docs, "Device Details").
"""
from __future__ import annotations

from dataclasses import dataclass

from .spice import Subckt

PREFIX = "sky130_fd_pr__"
SD_EXT = 0.29  # um, source/drain diffusion extension used for junction area


class DeviceError(ValueError):
    """A device was requested outside what the PDK model covers."""


@dataclass(frozen=True)
class FetModel:
    polarity: str  # "n" or "p"
    vmax: float    # |VGS| and |VDS| limit used here
    lmin: float
    wmin: float = 0.42
    wmax: float = 100.0
    lmax: float = 100.0


@dataclass(frozen=True)
class ResModel:
    width: float
    vmax: float = 5.0
    lmin: float = 0.5
    lmax: float = 200.0
    jmax: float = 500e-6   # A per um width, the PDK's limit
    jpref: float = 100e-6  # A per um width, the PDK's preferred limit


@dataclass(frozen=True)
class CapModel:
    vmax: float = 5.0
    wmin: float = 2.0
    wmax: float = 30.0


FETS = {
    "nfet_01v8": FetModel("n", 1.95, 0.15),
    "nfet_01v8_lvt": FetModel("n", 1.95, 0.15),
    "pfet_01v8": FetModel("p", 1.95, 0.15),
    "pfet_01v8_lvt": FetModel("p", 1.95, 0.35),
    "pfet_01v8_hvt": FetModel("p", 1.95, 0.15),
    "nfet_g5v0d10v5": FetModel("n", 5.5, 0.5),
    "pfet_g5v0d10v5": FetModel("p", 5.5, 0.5),
}
DIODES = ("diode_pw2nd_11v0", "diode_pd2nw_11v0")   # n+ in substrate, p+ in n-well, both 11 V
RESISTORS = {
    f"res_{kind}_po_{w}": ResModel(float(w.replace("p", ".")))
    for kind in ("high", "xhigh")
    for w in ("0p35", "0p69", "1p41", "2p85", "5p73")
}
CAPS = {"cap_mim_m3_1": CapModel(), "cap_mim_m3_2": CapModel()}


def _range(what: str, value: float, lo: float, hi: float) -> None:
    if not lo <= value <= hi:
        raise DeviceError(f"{what} = {value} um is outside {lo} to {hi} um")


def check_fet(model: str, w: float, l: float, nf: int = 1, m: int = 1) -> FetModel:
    if model not in FETS:
        raise DeviceError(f"unknown FET model {model!r}; known: {sorted(FETS)}")
    spec = FETS[model]
    if nf < 1 or m < 1:
        raise DeviceError("nf and m must be at least 1")
    _range(f"{model} finger width", w / nf, spec.wmin, spec.wmax)
    _range(f"{model} length", l, spec.lmin, spec.lmax)
    return spec


def fet(sub: Subckt, name: str, model: str, d: str, g: str, s: str, b: str,
        w: float, l: float, nf: int = 1, m: int = 1) -> None:
    """w is total width per copy. Fingers are netlisted as parallel devices of
    w/nf, so the PDK model bins see the real finger width."""
    check_fet(model, w, l, nf, m)
    wf = w / nf
    sub.add(name, PREFIX + model, (d, g, s, b), w=wf, l=l,
            ad=wf * SD_EXT, **{"as": wf * SD_EXT},
            pd=2 * (wf + SD_EXT), ps=2 * (wf + SD_EXT), m=nf * m)


def check_res(model: str, l: float, m: int = 1) -> ResModel:
    if model not in RESISTORS:
        raise DeviceError(f"unknown resistor {model!r}; known: {sorted(RESISTORS)}")
    if m < 1:
        raise DeviceError("m must be at least 1")
    spec = RESISTORS[model]
    _range(f"{model} length", l, spec.lmin, spec.lmax)
    return spec


def res(sub: Subckt, name: str, model: str, a: str, b: str, body: str,
        l: float, m: int = 1) -> None:
    check_res(model, l, m)
    sub.add(name, PREFIX + model, (a, b, body), l=l, m=m)


def check_cap(model: str, w: float, l: float, m: int = 1) -> CapModel:
    if model not in CAPS:
        raise DeviceError(f"unknown capacitor {model!r}; known: {sorted(CAPS)}")
    if m < 1:
        raise DeviceError("m must be at least 1")
    spec = CAPS[model]
    _range(f"{model} width", w, spec.wmin, spec.wmax)
    _range(f"{model} length", l, spec.wmin, spec.wmax)
    return spec


def cap(sub: Subckt, name: str, model: str, a: str, b: str,
        w: float, l: float, m: int = 1) -> None:
    check_cap(model, w, l, m)
    # m multiplies the capacitance. mf only scales the PDK's mismatch term.
    sub.add(name, PREFIX + model, (a, b), w=w, l=l, mf=m, m=m)


def diode(sub: Subckt, name: str, model: str, a: str, c: str, w: float, l: float, m: int = 1) -> None:
    """m strips of w x l in parallel. The PDK's level 3 models want area in 1e-12 um2 units."""
    if model not in DIODES:
        raise DeviceError(f"unknown diode {model!r}; known: {DIODES}")
    if m < 1 or min(w, l) < 0.45:
        raise DeviceError("a diode needs m of at least 1 and sides of at least 0.45 um")
    sub.add(name, PREFIX + model, (a, c), area=m * w * l * 1e12, perim=2 * m * (w + l) * 1e6)
