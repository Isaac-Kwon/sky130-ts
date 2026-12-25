"""L1: cells built only from L0 primitives. All logic runs in the switch domain."""
from __future__ import annotations

from .config import SwitchSlice
from .primitives import fet
from .spice import Subckt, tag

N5, P5 = "nfet_g5v0d10v5", "pfet_g5v0d10v5"
L5 = 0.5


def inv(m: int = 1) -> Subckt:
    s = Subckt(f"inv_m{m}", ("a", "y", "vsw", "vss"))
    fet(s, "n", N5, "y", "a", "vss", "vss", 1.0, L5, m=m)
    fet(s, "p", P5, "y", "a", "vsw", "vsw", 2.0, L5, m=m)
    return s


def nand(n: int) -> Subckt:
    ins = tuple(f"a{i}" for i in range(n))
    s = Subckt(f"nand{n}", ins + ("y", "vsw", "vss"))
    for i, a in enumerate(ins):
        top = "y" if i == 0 else f"n{i}"
        bot = "vss" if i == n - 1 else f"n{i + 1}"
        fet(s, f"n{i}", N5, top, a, bot, "vss", float(n), L5)
        fet(s, f"p{i}", P5, "y", a, "vsw", "vsw", 2.0, L5)
    return s


def tgate(sw: SwitchSlice, m: int) -> Subckt:
    """m identical slices in parallel, so Ron is the slice Ron divided by m."""
    s = Subckt(f"tg_n{tag(sw.wn)}_p{tag(sw.wp)}_l{tag(sw.l)}_m{m}",
               ("a", "b", "sel", "selb", "vsw", "vss"))
    fet(s, "n", sw.nmos, "a", "sel", "b", "vss", sw.wn, sw.l, m=m)
    fet(s, "p", sw.pmos, "a", "selb", "b", "vsw", sw.wp, sw.l, m=m)
    return s


def select_logic() -> Subckt:
    """Slot select: sel is high when both the row and the column line are high."""
    rails = {"vsw": "vsw", "vss": "vss"}
    s = Subckt("select", ("row", "col", "sel", "selb", "vsw", "vss"))
    s.add("nand", nand(2), {"a0": "row", "a1": "col", "y": "n", **rails})
    s.add("p", inv(2), {"a": "n", "y": "sel", **rails})
    s.add("n", inv(2), {"a": "sel", "y": "selb", **rails})
    return s


def column_switch(sw: SwitchSlice, m: int) -> Subckt:
    """Connects one column's drain force bus to the trunk."""
    rails = {"vsw": "vsw", "vss": "vss"}
    s = Subckt(f"colsw_m{m}", ("col", "df", "dfc", "vsw", "vss"))
    s.add("n", inv(4), {"a": "col", "y": "colb", **rails})
    s.add("p", inv(4), {"a": "colb", "y": "colt", **rails})
    s.add("tg", tgate(sw, m), {"a": "df", "b": "dfc", "sel": "colt", "selb": "colb", **rails})
    return s


def level_shifter() -> Subckt:
    """1.8 V input to switch-domain output, non-inverting."""
    s = Subckt("lvlshift", ("a", "y", "vdd", "vsw", "vss"))
    fet(s, "ni", "nfet_01v8", "ab", "a", "vss", "vss", 1.0, 0.15)
    fet(s, "pi", "pfet_01v8", "ab", "a", "vdd", "vdd", 2.0, 0.15)
    fet(s, "n1", N5, "q", "a", "vss", "vss", 5.0, L5, m=2)
    fet(s, "n2", N5, "qb", "ab", "vss", "vss", 5.0, L5, m=2)
    fet(s, "p1", P5, "q", "qb", "vsw", "vsw", 0.42, 1.0)
    fet(s, "p2", P5, "qb", "q", "vsw", "vsw", 0.42, 1.0)
    s.add("o", inv(2), {"a": "q", "y": "y", "vsw": "vsw", "vss": "vss"})
    return s
