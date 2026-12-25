"""Decide, for each unit, whether the drain force switch leaves enough headroom.

The SMU regulates the voltage seen by the sense line, so the force pad has to
move by I * (Ron_slot + Ron_column + Rbus) beyond the DUT voltage. That is acceptable while
  1. the drop stays within headroom.max_drop, and
  2. the pad stays within [pad_margin, vsw_min - pad_margin].
The source force bus has no switch, but its wire resistance moves the source of the DUT
by I * Rbus. headroom.max_source_lift bounds that.
For resistors the PDK's current density limit is applied as well.
Ron is the worst case over corners, temperature and the vsw tolerance, taken as
the maximum over the voltage range the switch spans.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from . import units
from .characterize import dut_key, switch_key, vsw_points
from .config import Config, UnitSpec
from .primitives import RESISTORS

GRID = 37


class MissingData(LookupError):
    pass


@dataclass(frozen=True)
class Verdict:
    status: str            # PASS, LIMITED or N/A (no DC current)
    imax: float = 0.0      # A, worst-case DUT current at full bias
    ilimit: float = 0.0    # A, largest current allowed at every DUT voltage
    drop: float = 0.0      # V, worst force-switch drop at imax
    ron: float = 0.0       # ohm, worst Ron + Rbus over the path used
    vrange: tuple[float, float] | None = None  # drain voltages usable at imax
    waiver: str = ""
    note: str = ""
    voltage_ok: bool = True  # headroom holds at every DUT voltage
    lift: float = 0.0        # V, movement of the source at imax

    @property
    def text(self) -> str:
        if self.status == "N/A":
            return "no DC current through the force switch"
        s = (f"force path up to {self.ron:.0f} ohm, drop {self.drop * 1e3:.1f} mV "
             f"at {self.imax * 1e3:.3g} mA" + (f"; {self.note}" if self.note else ""))
        if self.status == "PASS":
            return s
        s += f"; keep the current below {self.ilimit * 1e3:.3g} mA"
        if self.voltage_ok:
            return s
        if self.vrange is None:
            return s + " (full current is not usable at any drain voltage)"
        return (s + f" (at full current only {self.vrange[0]:.2f} to {self.vrange[1]:.2f} V "
                    "on the drain is usable)")


class _Switch:
    def __init__(self, cfg: Config, data: dict):
        self.tables = []
        # Slot and column switches in series, both in the same worst case.
        series = 1 / cfg.switch.force + 1 / cfg.switch.column
        for v in vsw_points(cfg):
            t = data["switch"].get(switch_key(cfg.slice, v))
            if t is None:
                raise MissingData(f"no Ron data for {switch_key(cfg.slice, v)}; "
                                  "run `python -m muxts characterize` first")
            self.tables.append((np.array(t["v"]), np.array(t["ron_worst"]) * series))
        self.rbus = cfg.r_bus_max
        self.lo = cfg.headroom.pad_margin
        self.hi = min(vsw_points(cfg)) - cfg.headroom.pad_margin
        self.max_drop = cfg.headroom.max_drop

    def r_span(self, a: float, b: float) -> float:
        a, b = min(a, b), max(a, b)
        worst = 0.0
        for v, r in self.tables:
            inside = r[(v >= a) & (v <= b)]
            worst = max(worst, *np.interp([a, b], v, r), *inside)
        return worst + self.rbus

    def path(self, vd: float, i: float, sign: int) -> tuple[bool, float]:
        """(within limits, resistance) with drain at vd carrying i.
        sign is +1 when the pad sits above the drain, -1 when below."""
        limit = self.max_drop
        room = self.hi - vd if sign > 0 else vd - self.lo
        r = self.r_span(vd, vd)
        for _ in range(30):
            drop = i * r
            if drop > min(limit, room):
                return False, self.r_span(vd, vd + sign * max(0.0, min(limit, room)))
            new = self.r_span(vd, vd + sign * drop)
            if new - r < 1e-6:
                break
            r = new
        return True, r


def assess(u: UnitSpec, cfg: Config, data: dict) -> Verdict:
    if u.type not in ("fet", "res"):
        return Verdict("N/A")
    key = dut_key(u, cfg.supplies.vdd)
    if key not in data["dut_imax"]:
        raise MissingData(f"no current data for {key}; run `python -m muxts characterize` first")
    imax = data["dut_imax"][key]
    sw = _Switch(cfg, data)
    s = cfg.supplies
    pmos = units.make(u).source == "sfp"
    lo, hi, sign = (s.vsp - s.vdd, s.vsp, -1) if pmos else (0.0, s.vdd, 1)
    grid = np.linspace(lo, hi, GRID)
    res = [sw.path(v, imax, sign) for v in grid]
    ron = max(r for _, r in res)
    good = [v for v, (ok, _) in zip(grid, res) if ok]
    ok_all = lambda i: all(sw.path(v, i, sign)[0] for v in grid)
    if len(good) == GRID:
        ilimit = imax
    else:
        a, b = 0.0, imax
        for _ in range(40):
            mid = (a + b) / 2
            a, b = (mid, b) if ok_all(mid) else (a, mid)
        ilimit = a
    ok, note = len(good) == GRID, ""
    if u.type == "res":
        spec = RESISTORS[u.model]
        width = spec.width * u.m
        density = f"{imax / width * 1e6:.0f} uA/um"
        if imax > spec.jmax * width:
            ok, ilimit = False, min(ilimit, spec.jmax * width)
            note = f"{density} is above the PDK limit of {spec.jmax * 1e6:.0f}"
        elif imax > spec.jpref * width:
            note = f"{density} is above the PDK's preferred {spec.jpref * 1e6:.0f}"
    lift = imax * cfg.r_bus_max
    if lift > cfg.headroom.max_source_lift:
        ok, ilimit = False, min(ilimit, cfg.headroom.max_source_lift / cfg.r_bus_max)
        note = "; ".join(filter(None, [note, f"the source bus moves by {lift * 1e3:.0f} mV"]))
    return Verdict("PASS" if ok else "LIMITED", imax, ilimit, imax * ron, ron,
                   (float(good[0]), float(good[-1])) if good else None, u.waiver, note,
                   len(good) == GRID, lift)
