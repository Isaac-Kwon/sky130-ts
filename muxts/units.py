"""L2: test units. Every unit has the same ports, so the decoder and the array
never need to know what is inside. To add a device kind, subclass Unit, write
dut(), and register it in UNITS.

Ports
  row col    the slot is on when both are high (switch domain)
  df         drain force bus of this column, reaches the DUT through a transmission gate
  ds ss      drain and source sense buses, through transmission gates
  g          gate bus, through a transmission gate
  sfn        source force bus for everything except PMOS, no switch in series
  sfp        source and n-well force bus for PMOS, no switch in series
sfn and sfp are separate because sfp sits above the 1.8 V device limit
relative to ground while a PMOS is measured.
"""
from __future__ import annotations

from dataclasses import replace

from . import cells
from .config import Config, UnitSpec
from .primitives import FETS, PREFIX, cap, fet, res
from .spice import Instance, Subckt, tag

SHORT = (1.9, 0.4)  # width and length of the metal 3 strip that forms the short
PORTS = ("row", "col", "df", "ds", "g", "sfn", "sfp", "ss", "vsw", "vss")


class Unit:
    has_gate = False

    def __init__(self, spec: UnitSpec):
        self.spec = spec

    @property
    def source(self) -> str:
        return "sfn"

    def dut(self, s: Subckt) -> None:
        """Add the device between internal node d, the source bus and node gi."""

    def dut_name(self) -> str:
        u = self.spec
        parts = [u.model or u.type]
        parts += [f"{k}{tag(getattr(u, k))}" for k in ("w", "l") if getattr(u, k)]
        parts += [f"{k}{getattr(u, k)}" for k in ("nf", "m") if getattr(u, k) != 1]
        return "_".join(parts + (["dnw"] if u.dnw else []))

    def drawn_dut(self, s: Subckt) -> None:
        """The device as the layout draws it, for LVS."""
        self.dut(s)

    def subckt(self, cfg: Config, drawn: bool = False,
               contact: tuple[float, float] | None = None, suffix: str = "") -> Subckt:
        """contact: resistance in ohm from the drain and source sense taps to the device,
        taken from the layout. suffix keeps the names of such units apart."""
        s = Subckt("unit_" + self.dut_name() + suffix, PORTS)
        rails = {"vsw": "vsw", "vss": "vss"}
        on = {"sel": "sel", "selb": "selb", **rails}
        off = {"sel": "selb", "selb": "sel", **rails}
        tg = lambda m: cells.tgate(cfg.slice, m)
        s.add("sel", cells.select_logic(), {"row": "row", "col": "col", **on})
        s.add("df", tg(cfg.switch.force), {"a": "df", "b": "d", **on})
        s.add("ds", tg(cfg.switch.sense), {"a": "ds", "b": "d", **on})
        s.add("ss", tg(cfg.switch.sense), {"a": "ss", "b": self.source, **on})
        if self.has_gate:
            s.add("g", tg(cfg.switch.gate), {"a": "g", "b": "gi", **on})
            # Unselected: hold the gate at the source, so VGS = 0.
            s.add("clamp", tg(1), {"a": "gi", "b": self.source, **off})
        first = len(s.instances)
        (self.drawn_dut if drawn else self.dut)(s)
        if contact:
            inner = {"d": "d_dut", self.source: "s_dut"}
            s.instances[first:] = [replace(x, nets=tuple(inner.get(n, n) for n in x.nets))
                                   for x in s.instances[first:]]
            s.resistor("kd", "d", "d_dut", contact[0])
            s.resistor("ks", "s_dut", self.source, contact[1])
        return s


class FetUnit(Unit):
    has_gate = True

    @property
    def is_pmos(self) -> bool:
        return FETS[self.spec.model].polarity == "p"

    @property
    def source(self) -> str:
        return "sfp" if self.is_pmos else "sfn"

    def dut(self, s: Subckt) -> None:
        u = self.spec
        body = self.source if self.is_pmos or u.dnw else "vss"
        fet(s, "dut", u.model, "d", "gi", self.source, body, u.w, u.l, u.nf, u.m)


class ResUnit(Unit):
    def dut(self, s: Subckt) -> None:
        res(s, "dut", self.spec.model, "d", "sfn", "vss", self.spec.l, self.spec.m)


class CapUnit(Unit):
    def dut(self, s: Subckt) -> None:
        cap(s, "dut", self.spec.model, "d", "sfn", self.spec.w, self.spec.l, self.spec.m)


class OpenUnit(Unit):
    """Switches only. Baseline for leakage and capacitance subtraction."""


class ShortUnit(Unit):
    """Drain tied to source. Measures the series path itself."""
    def dut(self, s: Subckt) -> None:
        s.resistor("short", "d", "sfn", 1e-3)

    def drawn_dut(self, s: Subckt) -> None:
        s.instances.append(Instance("Rshort", ("d", "sfn"), PREFIX + "res_generic_m3",
                                    (("w", SHORT[0]), ("l", SHORT[1]))))


UNITS = {"fet": FetUnit, "res": ResUnit, "cap": CapUnit,
         "open": OpenUnit, "short": ShortUnit}


def make(spec: UnitSpec) -> Unit:
    return UNITS[spec.type](spec)
