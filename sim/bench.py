"""Testbenches T1 to T4. Each returns plain numbers; run_all.py judges them."""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np

from muxts import array, cells, esd, sim
from muxts.config import Config
from muxts.spice import Instance, Subckt, num, render

# Default gmin (1e-12 S) would swamp the leakage currents of interest. KLU gives the
# same answers as the default solver and is much faster on large arrays.
OPTIONS = ".option gmin=1e-14 abstol=1e-15 reltol=1e-4 klu\n"
# Tolerances for logic levels and for capacitances at 1 MHz. With those above, runs of the extracted chip stop at an
# address edge or a singular matrix. Capacitor errors of 256 and 1024 slots differ by at most 0.03 % of the reading.
LOOSE = ".option gmin=1e-12 abstol=1e-12 reltol=1e-3 klu\n"
# Current and capacitance comparisons also get 1 TOhm from every node to ground. Without it the floating
# nodes of off slots keep sweeps of 256 slots from converging. It draws about 2 pA per
# node, against the 1 uA from which errors are judged. The leakage test runs without it.
SHUNT = ".option rshunt=1e12 itl2=400\n"


# Extracted netlists to use in place of the generated one, by configuration name.
EXTRACTED: dict[str, Path] = {}
# Resistance between sense taps and device to put into the generated one, likewise.
CONTACTS: dict[str, dict[int, tuple[float, float]]] = {}
# Set to simulate the generated circuit with its pads and ESD protection, with this many ohm between
# each force pad and the core.
PADS: float | None = None


class Extracted(Subckt):
    """A netlist file from the layout tools, used as it is."""

    def __init__(self, path: Path):
        self.text = path.read_text()
        head = re.search(r"^\.subckt (.*(?:\n\+.*)*)", self.text, re.M)[1].replace("\n+", " ").split()
        super().__init__(head[0], tuple(head[1:]))

    def body(self) -> str:
        return self.text


def _top(cfg: Config, column: int | None = None) -> tuple[Subckt, str, list[str]]:
    path = EXTRACTED.get(cfg.name)
    top = Extracted(path) if path else array.array(cfg, contacts=CONTACTS.get(cfg.name), column=column)
    if PADS is not None and not path:
        top = esd.chip(cfg, core=top, r_force=PADS)
    addr = [f"a{i}" for i in range(array.address_bits(cfg))]
    return top, f"Xdut {' '.join(top.ports)} {top.name}", addr


def _render(top: Subckt) -> str:
    return sim.plain_diodes(render(top))


def _supplies(cfg: Config, vsw: float) -> str:
    return f"Vvsw vsw 0 {vsw}\nVvdd vdd 0 {cfg.supplies.vdd}\nVvss vss 0 0\n"


# ---------------------------------------------------------------- T2 decoder
PERIOD = 200e-9
SEL_LOAD = 300e-15  # F, above the gate load of one unit's switches


def decoder_job(cfg: Config, vsw: float, vdd: float, corner: str, temp: float,
                full: bool = False, hold_en: bool = False,
                visit: list[int] | None = None, r_supply: dict[str, float] | None = None,
                options: str = OPTIONS) -> dict:
    """Step through the slots in visit (default: all), EN low around each change. r_supply puts
    resistors between the supplies and the circuit. With hold_en the EN
    line stays high, as a control that the overlap check can fail. Unless full,
    each unit is reduced to its select logic and capacitors, so that large arrays stay
    quick to simulate."""
    period = PERIOD
    top, inst, addr = _top(cfg)
    if not full and not isinstance(top, Extracted):
        load = Subckt("load", ("row", "col", "vsw", "vss"))
        load.add("sel", cells.select_logic(), {p: p for p in cells.select_logic().ports})
        for p in ("sel", "selb"):
            load.instances.append(Instance(f"C{p}", (p, "vss"), num(SEL_LOAD)))
        rows = cfg.array.rows
        top.instances = [i for i in top.instances if not i.name.startswith(("Xu", "R", "Xcs"))]
        for i in range(cfg.slots):
            c, r = divmod(i, rows)
            top.add(f"u{i}", load, {"row": f"row{r}", "col": f"col{c}", "vsw": "vsw", "vss": "vss"})
    ss = array.slots(cfg)
    codes = [ss[i].address for i in (visit or range(cfg.slots))]
    edge = 1e-9

    def pwl(name: str, levels: list[tuple[float, int]]) -> str:
        pts, last = [f"0 {levels[0][1] * vdd}"], levels[0][1]
        for t, v in levels[1:]:
            if v != last:
                pts += [f"{t:.6g} {last * vdd}", f"{t + edge:.6g} {v * vdd}"]
                last = v
        return f"V{name} {name} 0 PWL({' '.join(pts)})"

    lines = [_render(top), options, inst]
    for n, v in (("vsw", vsw), ("vdd", vdd), ("vss", 0)):
        r = (r_supply or {}).get(n)
        lines.append(f"V{n} {n}_pad 0 {v}\nR{n} {n}_pad {n} {r}" if r else f"V{n} {n} 0 {v}")
    lines += ["Vdf df 0 0\nVds ds 0 0\nVg g 0 0\nVsfn sfn 0 0\nVsfp sfp 0 0\nVss ss 0 0"]
    for b, a in enumerate(addr):
        lines.append(pwl(a, [(k * period, c >> b & 1) for k, c in enumerate(codes)]))
    en = [(0.0, 1 if hold_en else 0)]
    if not hold_en:
        for k in range(len(codes)):
            en += [((k + 0.25) * period, 1), ((k + 0.75) * period, 0)]
    lines.append(pwl("en", en))
    node = "xdut.xu{i}.{p}"
    if isinstance(top, Extracted):          # in a chip the nets of the core carry its cell name
        node = "xdut." + re.search(r"\s(\S*)sel0\s", top.text)[1] + "{p}{i}"
    vecs = [f"v({node.format(p=p, i=i)})" for p in ("sel", "selb") for i in range(cfg.slots)]
    pads = "i(Vvdd) i(Vvsw) i(Vvss)"
    ctl = (f"save {' '.join(vecs)} {pads}\ntran 1n {len(codes) * period:.6g}\n"
           f"wrdata dec.data {' '.join(vecs)}\nwrdata pads.data {pads}")
    return dict(deck="\n".join(lines), control=ctl, corner=corner, temp=temp)


def decoder_check(cfg: Config, data: np.ndarray, vsw: float,
                  visit: list[int] | None = None) -> dict:
    n, period = cfg.slots, PERIOD
    t, sel, selb = data[:, 0], data[:, 1:1 + n], data[:, 1 + n:1 + 2 * n]
    on = (sel > vsw / 2) | (selb < vsw / 2)  # either half of a switch conducting
    errors = []
    for k, slot in enumerate(visit or range(n)):
        for frac, want in ((0.7, slot), (0.98, None)):
            i = np.searchsorted(t, (k + frac) * period) - 1
            got = np.flatnonzero(on[i])
            expect = [] if want is None else [want]
            if list(got) != expect:
                errors.append(f"slot {slot} at {frac} period: {list(got)} selected")
            hi = sel[i, expect].min(initial=vsw)
            lo = np.delete(sel[i], expect).max(initial=0)
            if hi < 0.95 * vsw or lo > 0.05 * vsw:
                errors.append(f"slot {slot} at {frac} period: weak levels {hi:.2f}/{lo:.2f} V")
    return {"max_on": int(on.sum(axis=1).max()), "errors": errors}


# ------------------------------------------------- T3 and T4 DC measurements
def _biased(cfg: Config, vsw: float, pmos: bool, column: int | None = None) -> tuple[str, float]:
    """Array with a voltage source on each pad, EN high. Vdf is the drain pad."""
    top, inst, addr = _top(cfg, column)
    vs = cfg.supplies.vsp if pmos else 0.0
    bus, idle = ("sfp", "sfn") if pmos else ("sfn", "sfp")
    deck = [_render(top), OPTIONS, _supplies(cfg, vsw), inst,
            f"Vdf df 0 {vs}", f"Vs {bus} 0 {vs}", f"Vidle {idle} 0 0",
            f"Vg g 0 {vs}", f"Ven en 0 {cfg.supplies.vdd}"]
    deck += [f"V{a} {a} 0 0" for a in addr]
    return "\n".join(deck), vs


def _select(cfg: Config, slot: array.Slot) -> list[str]:
    return [f"alter Va{b} dc = {(slot.address >> b & 1) * cfg.supplies.vdd}"
            for b in range(array.address_bits(cfg))]


def compare_job(cfg: Config, vsw: float, slot: array.Slot, corner: str, temp: float,
                sweeps: tuple[str, ...] = ("lin", "sat", "out"), coarse: int = 1,
                alone: bool = False, offsets=None) -> dict:
    """Kelvin measurement of one DC DUT through the array, next to a bare copy.

    The bare copy is driven by ideal followers from the voltages on the sense
    pads. So both see what the instrument believes the DUT bias is, and any
    difference in current is error added by the multiplexer. The pad is swept
    past the DUT range to leave room for the switch drop. coarse multiplies the
    step. alone leaves out the units of all
    other columns. offsets, from sense_offsets, corrects the sensed voltages."""
    pmos = slot.unit.source == "sfp"
    deck, vs = _biased(cfg, vsw, pmos, slot.index // cfg.array.rows if alone else None)
    deck += "\n" + SHUNT
    sg, vdd = (-1 if pmos else 1), cfg.supplies.vdd
    ref = Subckt("bare", ("d", "gi", slot.unit.source, "vss"))
    slot.unit.dut(ref)
    follow = "\nErd rdx 0 ds 0 1\nVr rdx rd 0\nErs rs 0 ss 0 1"
    if offsets:
        follow = "\nVr rdx rd 0" + "".join(f"\nB{a} {b} 0 v = v({pad})-({k:.6g}*v(df)+({c:.6g}))"
                                          for (a, b, pad), (k, c) in zip((("rd", "rdx", "ds"), ("rs", "rs", "ss")), offsets))
    deck = ref.body() + "\n" + deck + (follow +
                                      "\nXref rd g rs 0 bare")
    save = "i(Vdf) i(Vr) v(df) v(ds) v(ss)"
    ctl = _select(cfg, slot)
    end = vs + sg * (vdd + cfg.headroom.max_drop)
    if slot.unit.has_gate:
        for name, vds, step in (("lin", 0.1, 0.02 if coarse < 4 else 0.05), ("sat", vdd, 0.05)):
            if name not in sweeps:
                continue
            ctl += [f"alter Vdf dc = {vs + sg * vds}",
                    f"dc Vg {vs} {vs + sg * vdd} {sg * step * coarse}", f"wrdata {name}.data {save}"]
        ctl.append(f"alter Vg dc = {vs + sg * vdd}")
    if "out" in sweeps:
        ctl += [f"dc Vdf {vs} {end} {sg * 0.05 * coarse}", f"wrdata out.data {save}"]
    return dict(deck=deck, control="\n".join(ctl), corner=corner, temp=temp)


def open_job(cfg: Config, vsw: float, slot: array.Slot, pmos: bool, corner: str, temp: float,
             alone: bool = False, sense: bool = False) -> dict:
    """The same drain sweep with the open slot of a column selected: the leakage
    baseline a real measurement would subtract. sense also records the sense pads."""
    deck, vs = _biased(cfg, vsw, pmos, slot.index // cfg.array.rows if alone else None)
    deck += "\n" + SHUNT
    sg = -1 if pmos else 1
    end = vs + sg * (cfg.supplies.vdd + cfg.headroom.max_drop)
    ctl = _select(cfg, slot) + [f"dc Vdf {vs} {end} {sg * 0.05}", "wrdata open.data i(Vdf)" + " v(ds) v(ss)" * sense]
    return dict(deck=deck, control="\n".join(ctl), corner=corner, temp=temp)


def sense_offsets(curve: np.ndarray, vs: float) -> list[tuple[float, float]]:
    """Error of the drain and source sense pads against the drain pad voltage, as straight lines.
    Leakage of all the off sense switches flows through the one that is on. With the baseline slot
    selected no current flows in the force path, so the difference between sense and force is this error.
    That needs a FET as baseline: a real open slot leaves the drain sense pad floating."""
    v = curve[:, 0]
    return [tuple(np.polyfit(v, curve[:, 2] - v, 1)), tuple(np.polyfit(v, curve[:, 3] - vs, 1))]


def settled(curve: np.ndarray) -> tuple[np.ndarray, int]:
    """Drop isolated points of a leakage sweep that ngspice accepted before they settled.
    Leakage changes slowly from one point to the next, so a point more than ten times above
    both neighbours, and above 1 nA, is not physical. Neither is one a hundred times above the
    median, which also catches several such points in a row. Returns the rest and how many went."""
    i = np.abs(curve[:, 1])
    near = np.maximum(np.r_[i[1], i[:-1]], np.r_[i[1:], i[-2]])
    bad = i > np.maximum(np.minimum(10 * near, 100 * np.median(i)), 1e-9)
    return curve[~bad], int(bad.sum())


def possible(sweep: np.ndarray, vsw: float) -> tuple[np.ndarray, int]:
    """Drop points of a device sweep where a sense pad sits outside the supplies. Nothing in the
    circuit can drive it there, so ngspice accepted a false solution. Returns the rest and how many went."""
    ok = ((sweep[:, 4:6] > -0.3) & (sweep[:, 4:6] < vsw + 0.3)).all(axis=1)
    return sweep[ok], int((~ok).sum())


def compare(cfg: Config, slot: array.Slot, res: dict, baseline: np.ndarray,
            imin: float = 1e-6, step: float = 0.05) -> dict:
    """Errors above imin, as measured (err_raw) and after subtracting the open
    slot (err). i_raw_1pct is the bare current above which err_raw stays below 1 %.
    Points with less than 10 mV across the device do not count: there the shift of the sense
    lines is the whole drain voltage, and a relative error means nothing."""
    err, raw, need, drop, pad = 0.0, 0.0, 0.0, 0.0, []
    order = np.argsort(baseline[:, 0])
    bv, bi = baseline[order, 0], baseline[order, 1]
    for k in ("lin", "sat", "out"):
        if k not in res:
            continue
        d = res[k]
        ir, vds = np.abs(d[:, 2]), np.abs(d[:, 4] - d[:, 5])
        e_raw = np.abs(np.abs(d[:, 1]) - ir)
        e_cor = np.abs(np.abs(d[:, 1] - np.interp(d[:, 3], bv, bi)) - ir)
        inside = vds <= cfg.supplies.vdd + step  # one sweep step of overshoot
        big = inside & (vds > 0.01) & (ir > imin)
        if big.any():
            err = max(err, (e_cor[big] / ir[big]).max())
            raw = max(raw, (e_raw[big] / ir[big]).max())
            off = big & (e_raw > 0.01 * ir)
            need = max(need, ir[off].max(initial=0))
        drop = max(drop, np.abs(d[inside, 3] - d[inside, 4]).max())
        pad += [d[inside, 3].min(), d[inside, 3].max()]
    out = res["out"]
    reached = np.abs(out[:, 4] - out[:, 5]).max() >= cfg.supplies.vdd - 1e-6
    return dict(slot=slot.index, label=slot.label, kind=slot.unit.spec.type, err=float(err),
                err_raw=float(raw), i_raw_1pct=float(need), drop=float(drop), pad_min=float(min(pad)), pad_max=float(max(pad)),
                full_bias=bool(reached))


def vt_extrapolated(lin: np.ndarray, column: int) -> float:
    """|Vt| from the tangent at peak gm in the linear region, using the measured
    VDS and VGS. column 1 is the multiplexed current, 2 the bare device."""
    x, vds = np.abs(lin[:, 0] - lin[:, 5]), np.abs(lin[:, 4] - lin[:, 5])
    g = np.abs(lin[:, column]) / vds
    gm = np.gradient(g, x)
    k = int(gm.argmax())
    return float(x[k] - g[k] / gm[k] - vds[k] / 2)


def cap_job(cfg: Config, vsw: float, corner: str, temp: float, freq: float = 1e5,
            only: list[int] | None = None, options: str = OPTIONS) -> dict:
    """AC current into the drain force pad for each capacitor and the open slot of its column,
    and the same capacitor on ideal sources. only limits it to some slots."""
    top, inst, addr = _top(cfg)
    deck = [_render(top), options, _supplies(cfg, vsw), inst, f"Ven en 0 {cfg.supplies.vdd}",
            "Vdf df 0 dc 0 ac 1\nVg g 0 0\nVsfn sfn 0 0\nVsfp sfp 0 0\nVss ss 0 0",
            "Rds ds 0 1e12", SHUNT]
    deck += [f"V{a} {a} 0 0" for a in addr]
    caps = [s for s in array.slots(cfg) if s.unit.spec.type == "cap" and (only is None or s.index in only)]
    ctl = ["save i(Vdf) " + " ".join(f"i(Vc{s.index})" for s in caps)]
    opens = {(o := array.column_open(cfg, s)).index: o for s in caps}
    for s in [*caps, *opens.values()]:
        i = s.index
        if s.unit.spec.type == "cap":
            sub = Subckt(f"direct{i}", ("d", "gi", s.unit.source, "vss"))
            s.unit.dut(sub)
            deck += [sub.body(), f"Vc{i} c{i} 0 dc 0 ac 1", f"X{i}ref c{i} 0 0 0 direct{i}"]
        ctl += _select(cfg, s) + [f"ac lin 1 {freq} {freq}",
                                  f"let cm{i} = -imag(i(Vdf))/(2*pi*{freq})", f"print cm{i}"]
        if s.unit.spec.type == "cap":
            ctl += [f"let cr{i} = -imag(i(Vc{i}))/(2*pi*{freq})", f"print cr{i}"]
        ctl.append("destroy all")    # every analysis otherwise keeps all node voltages
    return dict(deck="\n".join(deck), control="\n".join(ctl), corner=corner, temp=temp)


def cap_compare(cfg: Config, res: dict) -> tuple[float, list[dict]]:
    ss = array.slots(cfg)
    base = 0.0
    rows = []
    for s in ss:
        if s.unit.spec.type == "cap" and f"cr{s.index}" in res:
            base = res[f"cm{array.column_open(cfg, s).index}"]
            cm, cr = res[f"cm{s.index}"] - base, res[f"cr{s.index}"]
            rows.append(dict(slot=s.index, label=s.label, c_mux=cm, c_direct=cr,
                             err=abs(cm / cr - 1)))
    return base, rows


def leakage_job(cfg: Config, vsw: float, corner: str, temp: float) -> dict:
    """Drain pad current with an open slot selected and the drain near full bias.
    Whatever flows is not DUT current. The sweep is there for leakage()."""
    s = next(x for x in array.slots(cfg) if x.unit.spec.type == "open")
    deck, _ = _biased(cfg, vsw, False)
    vdd = cfg.supplies.vdd
    ctl = _select(cfg, s) + [f"dc Vdf {vdd - 0.08:g} {vdd + 0.081:g} 0.02", "wrdata leak.data i(Vdf)"]
    return dict(deck=deck, control="\n".join(ctl), corner=corner, temp=temp)


def leakage(res: dict) -> dict:
    """ngspice now and then accepts a point on this circuit before its floating nodes
    have settled, which shows up as a current thousands of times too large. The true
    curve is smooth, so use the median and count the points that disagree with it."""
    i = -res["leak"][:, 1]
    mid = float(np.median(i))
    return {"i_open": mid, "points": len(i), "outliers": int((np.abs(i - mid) > 0.3 * abs(mid)).sum())}
