"""L4: put units in slots, wire the buses, produce the address map."""
from __future__ import annotations

from dataclasses import dataclass

from . import cells, units
from .arrange import open_row, pair_sites, spread
from .config import QUIET_L, Config, UnitSpec
from .decoder import address, bits_for, decoder
from .spice import Subckt

PADS = ("df", "ds", "g", "sfn", "sfp", "ss")


@dataclass(frozen=True)
class Slot:
    index: int
    address: int
    unit: units.Unit
    spare: bool

    @property
    def label(self) -> str:
        if self.spare:
            return "spare"
        return self.unit.spec.name or self.unit.dut_name()


def slots(cfg: Config) -> list[Slot]:
    """Units fill the free slots, in config order unless array.spread is set. Leftover
    slots become open spares."""
    if cfg.array.spread:
        return [Slot(i, address(i, cfg.array.rows), units.make(u), spare)
                for i, (u, spare) in enumerate(spread(cfg))]
    todo, out = list(cfg.units), []
    for i in range(cfg.slots):
        reserved = cfg.array.open_per_column and i % cfg.array.rows == 0
        spare = not reserved and not todo
        spec = UnitSpec("open") if reserved or spare else todo.pop(0)
        out.append(Slot(i, address(i, cfg.array.rows), units.make(spec), spare))
    return out


def column_open(cfg: Config, slot: Slot) -> Slot:
    """The slot whose reading, with the gate off, is subtracted for a slot: the open slot of
    its column or, where a monitor took that place, another long FET on the same source bus.
    It has to sit in the same column, because the column switch cuts off the leakage of all others."""
    c = slot.index // cfg.array.rows
    same = [s for s in slots(cfg) if s.index // cfg.array.rows == c and s.unit.spec.type == "open"
            and not s.spare]
    if same:
        return same[0]
    quiet = [s for s in slots(cfg) if s.index // cfg.array.rows == c and s.unit.has_gate and s.index != slot.index
             and s.unit.source == slot.unit.source and s.unit.spec.l >= QUIET_L]
    if not quiet:
        raise ValueError(f"column {c} has no open slot and no long FET for slot {slot.index}")
    return min(quiet, key=lambda s: (s.index % cfg.array.rows != open_row(cfg, c),   # the monitor first
                                     s.unit.spec.w, -s.unit.spec.l, s.index))


def pairs(cfg: Config) -> list[tuple[Slot, Slot]]:
    """Equal devices side by side, for mismatch (array.pairs)."""
    ss = slots(cfg)
    if not cfg.array.pairs:
        return []
    return [(ss[i], ss[j]) for i, j in pair_sites(range(cfg.slots), cfg.array.rows)
            if ss[i].unit.spec == ss[j].unit.spec and ss[i].unit.spec.type in ("fet", "res", "cap")]


def address_bits(cfg: Config) -> int:
    return bits_for(cfg.array.rows) + bits_for(cfg.array.cols)


def array(cfg: Config, drawn: bool = False,
          contacts: dict[int, tuple[float, float]] | None = None,
          column: int | None = None) -> Subckt:
    """The complete circuit. drawn=True gives the netlist that LVS compares with the
    layout: buses are plain nets instead of resistor ladders. contacts gives, by slot, the
    resistance between the sense taps and the device (see layout/wires.py). With column, the units of all
    other columns are left out, to simulate one column of a large array faster."""
    n = address_bits(cfg)
    addr = [f"a{i}" for i in range(n)]
    top = Subckt(cfg.name, tuple(addr + ["en"] + list(PADS) + ["vdd", "vsw", "vss"]))
    for a in addr + ["en"]:
        top.add(f"ls_{a}", cells.level_shifter(),
                {"a": a, "y": f"{a}_h", "vdd": "vdd", "vsw": "vsw", "vss": "vss"})
    dec = decoder(cfg.array.rows, cfg.array.cols)
    top.add("dec", dec, {p: f"{p}_h" if p in addr + ["en"] else p for p in dec.ports})
    # Force buses carry current. A horizontal trunk feeds one vertical bus per
    # column. The drain bus passes a column switch, so that slots in other columns
    # do not leak into the pad.
    rows, cols = cfg.array.rows, range(cfg.array.cols)
    if drawn:
        trunk = lambda bus, c: bus
        node = lambda bus, i: f"dff{i // rows}" if bus == "df" else bus
    else:
        trunk = lambda bus, c: f"{bus}t{c}"
        node = lambda bus, i: f"{bus}_{i}"
        for bus in ("df", "sfn", "sfp"):
            for c in cols:
                top.resistor(f"{bus}t{c}", bus if c == 0 else f"{bus}t{c - 1}", f"{bus}t{c}",
                             cfg.array.r_trunk)
                foot = f"{bus}f{c}" if bus == "df" else f"{bus}t{c}"
                for r in range(rows):
                    top.resistor(f"{bus}{c * rows + r}",
                                 foot if r == 0 else f"{bus}_{c * rows + r - 1}",
                                 f"{bus}_{c * rows + r}", cfg.array.r_col)
    for c in cols:
        top.add(f"cs{c}", cells.column_switch(cfg.slice, cfg.switch.column), {
            "col": f"col{c}", "df": trunk("df", c), "dfc": f"dff{c}", "vsw": "vsw", "vss": "vss"})
    for s in slots(cfg):
        i = s.index
        c, r = divmod(i, rows)
        if column not in (None, c):
            continue
        contact = (contacts or {}).get(i)
        top.add(f"u{i}", s.unit.subckt(cfg, drawn, contact, f"_s{i}" if contact else ""), {
            "row": f"row{r}", "col": f"col{c}", "df": node("df", i), "sfn": node("sfn", i),
            "sfp": node("sfp", i), "ds": "ds", "ss": "ss", "g": "g",
            "vsw": "vsw", "vss": "vss"})
    return top
