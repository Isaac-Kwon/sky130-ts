"""Probe pads and ESD protection around the core.

Every signal pad has a diode to vsw and one to vss. Pads that only sense a voltage or drive a
gate also have a series resistor and a second, small diode pair behind it. Force pads carry
the device current and have none. RC clamps between vsw and vss and between vdd and vss conduct
the discharge and stay off in normal use. No published stress data exist for this process, so
the ratings are design targets checked by simulation (sim/esd.py)."""
from __future__ import annotations

from . import array
from .config import Config
from .primitives import diode, fet, res
from .spice import Subckt

COLUMNS = 11
MAX_ADDRESS = 10
# Pads from left to right. The upper row lies next to the core.
UPPER = ("df", "sfn", "sfp", "ds", "ss", "g", "vss", "vsw", "vdd", "en", "vss")
LOWER = tuple(f"a{i}" for i in range(MAX_ADDRESS)) + ("vss",)
FORCE = ("df", "sfn", "sfp")
SENSE = ("ds", "ss", "g")
STRIP_W, STRIP_L = 2.0, 40.0          # um, one strip of a pad diode
SMALL_L = 10.0                        # um, strip length of the second diode pair
N_DIODE, P_DIODE = "diode_pw2nd_11v0", "diode_pd2nw_11v0"
R_MODEL = "res_high_po_5p73"
FINGER = 50.0                         # um, gate finger of a clamp
# Clamps by pad column. The one for vdd sits below its pad.
CLAMPS = {1: "vsw", 4: "vsw", 7: "vsw", 8: "vdd", 10: "vsw"}


def pad_rows(cfg: Config) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Net of every pad, upper and lower row. Address pads that this size does not use are vss."""
    n = array.address_bits(cfg)
    if n > MAX_ADDRESS:
        raise ValueError(f"the pad block has {MAX_ADDRESS} address pads, this array needs {n}")
    return UPPER, tuple("vss" if p[0] == "a" and int(p[1:]) >= n else p for p in LOWER)


def filtered(net: str) -> bool:
    """Whether a series resistor sits between the pad and the core."""
    return net not in FORCE + ("vsw", "vdd", "vss")


def primary(strips: int) -> Subckt:
    s = Subckt(f"esd_pad_{strips}", ("pad", "vsw", "vss"))
    diode(s, "n", N_DIODE, "vss", "pad", STRIP_W, STRIP_L, strips)
    diode(s, "p", P_DIODE, "pad", "vsw", STRIP_W, STRIP_L, strips)
    return s


def supply_diode(strips: int) -> Subckt:
    """For the vsw pad: only the diode from vss."""
    s = Subckt(f"esd_supply_{strips}", ("pad", "vss"))
    diode(s, "n", N_DIODE, "vss", "pad", STRIP_W, STRIP_L, strips)
    return s


def secondary(length: float) -> Subckt:
    """Series resistor and small diode pair. up is the highest supply the inner node may reach."""
    s = Subckt("esd_input", ("pad", "in", "up", "vss"))
    res(s, "r", R_MODEL, "pad", "in", "vss", length)
    diode(s, "n", N_DIODE, "vss", "in", STRIP_W, SMALL_L, 1)
    diode(s, "p", P_DIODE, "in", "up", STRIP_W, SMALL_L, 1)
    return s


def clamp(fingers: int) -> Subckt:
    """The gate follows a fast rise of the supply and is let go after about 1 us."""
    n5, p5 = "nfet_g5v0d10v5", "pfet_g5v0d10v5"
    s = Subckt(f"esd_clamp_{fingers}", ("sup", "vss"))
    res(s, "t0", "res_xhigh_po_0p35", "sup", "rm", "vss", 40.0)     # two halves, to fit the tile
    res(s, "t1", "res_xhigh_po_0p35", "rm", "rc", "vss", 40.0)
    fet(s, "c", n5, "vss", "rc", "vss", "vss", 20.0, 10.0, m=2)
    fet(s, "p", p5, "trig", "rc", "sup", "sup", 40.0, 0.5, nf=4)
    fet(s, "n", n5, "trig", "rc", "vss", "vss", 5.0, 0.5)
    fet(s, "big", n5, "sup", "trig", "vss", "vss", FINGER * fingers, 0.5, nf=fingers)
    return s


def protection(cfg: Config, r_bus: float = 0.0, r_lead: float = 0.0) -> Subckt:
    """Everything between the pads and the core: pad nets keep their name, nets behind a
    resistor get _i. For discharge simulation r_bus puts a resistance between neighbouring pad
    columns of the supply buses and r_lead one between each pad and its diodes; the core then
    sees the supplies at vsw7, vdd8 and vss6, next to their pads."""
    p, rows = cfg.pads, pad_rows(cfg)
    where = {n: (r, c) for r, row in enumerate(rows) for c, n in enumerate(row) if n != "vss"}
    s = Subckt("esd_block", tuple(where) + tuple(f"{n}_i" for n in where if filtered(n)) + ("vss",))
    bus = (lambda n, c: f"{n}{c}") if r_bus else (lambda n, c: n)
    if r_bus:
        for n in ("vsw", "vdd", "vss"):
            for c in range(1, COLUMNS):
                s.resistor(f"{n}{c}", f"{n}{c - 1}", f"{n}{c}", r_bus)
        for r, row in enumerate(rows):
            for c, n in enumerate(row):
                if n in ("vsw", "vdd", "vss"):
                    s.resistor(f"pad{r}_{c}", n, f"{n}{c}", r_lead)
    for n, (_, c) in where.items():
        vsw, vss, pad = bus("vsw", c), bus("vss", c), n
        if r_bus and n not in ("vsw", "vdd"):
            pad = f"{n}_d"
            s.resistor(f"lead_{n}", n, pad, r_lead)
        elif r_bus:
            pad = f"{n}{c}"
        if n == "vsw":
            s.add("d_vsw", supply_diode(p.diode_strips), {"pad": pad, "vss": vss})
            continue
        s.add(f"d_{n}", primary(p.diode_strips), {"pad": pad, "vsw": vsw, "vss": vss})
        if filtered(n):
            up = vsw if n in SENSE else bus("vdd", c)
            s.add(f"i_{n}", secondary(p.r_input), {"pad": pad, "in": f"{n}_i", "up": up, "vss": vss})
    for c, sup in CLAMPS.items():
        s.add(f"c{c}", clamp(p.clamp_fingers), {"sup": bus(sup, c), "vss": bus("vss", c)})
    return s


def chip(cfg: Config, drawn: bool = False, core: Subckt | None = None, r_force: float = 0.0) -> Subckt:
    """The core with its pads. core: use this circuit in place of the usual array. r_force: ohm of
    wire between each force pad and the core, for simulation."""
    core = core or array.array(cfg, drawn=drawn)
    block = protection(cfg)
    s = Subckt(f"{cfg.name}_chip", core.ports)
    inner = {n: f"{n}_i" if filtered(n) or (r_force and n in FORCE) else n for n in core.ports}
    s.add("core", core, inner)
    for n in FORCE if r_force else ():
        s.resistor(f"wire_{n}", n, inner[n], r_force)
    s.add("esd", block, {n: n for n in block.ports})
    return s
