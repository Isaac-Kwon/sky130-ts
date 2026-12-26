"""Extract DC parameters from simulated pad readings and compare them with the same
extraction on the bare device, biased by ideal sources that know nothing of the array.

The other testbenches bias the bare device from the sense pads. That isolates the current
error, but hides whatever the bias itself does to a parameter. Here both are included.

usage: python sim/extract.py [run] [run256] [report]     (default: run report)
"""
from __future__ import annotations

import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import bench  # noqa: E402
from muxts import array, config, extract, sim  # noqa: E402
from muxts.spice import Subckt  # noqa: E402

DATA = ROOT / "reports" / "data"
CASES = (("tt", 27, 5.0), ("ss", 125, 4.5), ("ff", -40, 5.5), ("sf", 125, 4.5))
STEP_G, STEP_D = 0.02, 0.05
LOOP = 1e3  # gain of the SMU sense loop; leaves 1/1000 of the switch drop in VDS


def shunt(temp: float) -> str:
    """FET sweeps in the cold do not converge with the 1 TOhm used elsewhere. The higher
    iteration limits let the sense loop settle; without them some sweeps abort."""
    return f".option rshunt={1e13 if temp < 0 else 1e12:g} itl1=400 itl2=400\n"


def sweeps(slot, vdd: float, base: float, save: str) -> list[str]:
    """Control lines of the three FET sweeps, or of the one a resistor needs. base is where
    the swept sources sit at zero bias."""
    sg = -1 if slot.unit.source == "sfp" else 1
    if not slot.unit.has_gate:
        return [f"dc Vd 0 {vdd} {vdd / 6:g}", f"wrdata out.data {save}"]
    ctl = []
    for name, vds in (("lin", extract.VLIN), ("sat", vdd)):
        ctl += [f"alter Vd dc = {base + sg * vds}",
                f"dc Vg {base} {base + sg * vdd} {sg * STEP_G}", f"wrdata {name}.data {save}", "destroy all"]
    return ctl + [f"alter Vg dc = {base + sg * vdd}",
                  f"dc Vd {base} {base + sg * vdd} {sg * STEP_D}", f"wrdata out.data {save}"]


def column(cfg, slot) -> int | None:
    """Large arrays are simulated with the units of the slot's own column only. The column
    switches cut off the rest, which makes no difference at 27 °C and below."""
    return slot.index // cfg.array.rows if cfg.slots > 64 else None


def mux_job(cfg, slot, case, kelvin: bool) -> dict:
    """One device through the array. With kelvin the SMU drives the force pad until the
    sense pads show the wanted VDS, and refers the gate to the source sense pad. Without
    it the wanted voltages are simply put on the pads."""
    corner, temp, vsw = case
    pmos = slot.unit.source == "sfp"
    deck, vs = bench._biased(cfg, vsw, pmos, column(cfg, slot))
    if kelvin:
        deck = (deck.replace(f"Vdf df 0 {vs}", f"Vd want 0 0\nEa ea 0 ss ds {LOOP:g}\nEb eb ea want 0 {LOOP:g}\nVdf df eb {vs}")
                .replace(f"Vg g 0 {vs}", "Vg gx 0 0\nEg g gx ss 0 1"))
    else:
        deck = deck.replace(f"Vdf df 0 {vs}", f"Vd dx 0 {vs}\nVdf df dx 0")
    ctl = bench._select(cfg, slot) + sweeps(slot, cfg.supplies.vdd, 0.0 if kelvin else vs, "i(Vdf) v(df) v(ds) v(ss)")
    # The sense loop converges faster with the default solver
    return dict(deck=deck.replace(" klu", "") + "\n" + shunt(temp), control="\n".join(ctl), corner=corner, temp=temp)


def open_job(cfg, slot, case) -> dict:
    """Leakage into the drain pad with the open slot of the column selected."""
    corner, temp, vsw = case
    pmos = slot.unit.source == "sfp"
    deck, vs = bench._biased(cfg, vsw, pmos, column(cfg, slot))
    sg = -1 if pmos else 1
    ctl = bench._select(cfg, array.column_open(cfg, slot)) + [
        f"dc Vdf {vs} {vs + sg * (cfg.supplies.vdd + cfg.headroom.max_drop)} {sg * 0.05}",
        "wrdata open.data i(Vdf)"]
    return dict(deck=deck + "\n" + shunt(temp), control="\n".join(ctl), corner=corner, temp=temp)


def bare_job(cfg, slot, case) -> dict:
    """The device alone on ideal sources, with what the BSIM model itself reports."""
    corner, temp, _ = case
    sg = -1 if slot.unit.source == "sfp" else 1
    ref = Subckt("bare", ("d", "gi", slot.unit.source, "vss"))
    slot.unit.dut(ref)
    deck = ref.body() + "\nVd d 0 0\nVg g 0 0\nXref d g 0 0 bare\n" + bench.OPTIONS
    save, first = "i(Vd)", ""
    if slot.unit.has_gate:
        m = f"@m.xref.xdut.msky130_fd_pr__{slot.unit.spec.model}"
        save += "".join(f" {m}[{p}]" for p in ("vth", "gm", "gds"))
        first = f"save {save}\n"
    # PMOS source and well sit at 0 V here, only differences matter to the device
    return dict(deck=deck, control=first + "\n".join(sweeps(slot, cfg.supplies.vdd, 0.0, save)), corner=corner, temp=temp)


def curves(slot, r: dict, how: str, vdd: float, base: np.ndarray | None = None) -> dict:
    """Magnitudes a person at the instrument would write down. how is 'bare', 'pad' or
    'kelvin'. base is the open slot sweep to subtract at the pad voltage in use."""
    pmos = slot.unit.source == "sfp"
    out = {}
    for name in ("lin", "sat", "out"):
        if name not in r:
            continue
        d = r[name]
        i = d[:, 1].copy()
        if base is not None:
            o = base[np.argsort(base[:, 0])]
            i -= np.interp(d[:, 2], o[:, 0], o[:, 1])
        i = i if pmos else -i
        n = len(d)
        # Swept value as an exact grid, magnitudes from zero
        step = STEP_D if name == "out" else STEP_G
        x = np.arange(n) * (step if slot.unit.has_gate else vdd / 6)
        if name == "out":
            v = np.abs(d[:, 3] - d[:, 4]) if how == "kelvin" else x
        else:
            v = np.abs(d[:, 3] - d[:, 4]) if how == "kelvin" else np.full(n, extract.VLIN if name == "lin" else vdd)
        out[name] = (x, i, v)
    return out


def params(slot, c: dict) -> dict:
    u = slot.unit.spec
    if not slot.unit.has_gate:
        _, i, v = c["out"]
        return {"r": extract.resistance(v, i)}
    (x, lin, vl), (_, sat, vs), (_, out, vo) = c["lin"], c["sat"], c["out"]
    return extract.fet(extract.FetCurves(x, lin, vl, sat, vs, vo, out), u.w, u.l)


def model_values(r: dict) -> dict:
    """What the BSIM model says about itself: Vt and gm in the linear sweep, the mean gds
    over the top of the output sweep."""
    lin, out = r["lin"], r["out"]
    k = int(np.abs(lin[:, 3]).argmax())
    return {"vth": float(abs(lin[k, 2])), "beta": float(abs(lin[k, 3]) / extract.VLIN),
            "gds": float(np.abs(out[-13:, 4]).mean())}


def holds(slot, case) -> bool:
    """Whether the sense loop can be simulated. Below 0 °C it does not converge with a weak
    PMOS. There the pads get the plain voltages, and the sensed VDS, less than 5 mV lower,
    enters the extraction instead."""
    u = slot.unit.spec
    return case[1] >= 0 or slot.unit.source != "sfp" or u.w / u.l > 10


def solve(job: dict) -> dict:
    """Run a job. A few sweeps abort with the sense loop at full gain, so try a weaker one
    before giving up. VDS is recorded as sensed, so
    a weaker loop does not hide its error."""
    deck = job["deck"]
    weaker = deck.replace(f"ss ds {LOOP:g}", f"ss ds {LOOP / 5:g}").replace(f"want 0 {LOOP:g}", f"want 0 {LOOP / 5:g}")
    for d in dict.fromkeys((deck, weaker)):
        try:
            return sim.run(**dict(job, deck=d))
        except sim.SimError as e:
            last = e
    raise last


def measure(cfg, duts, cases, contacts: dict | None = None, pad: bool = True, workers=None) -> list[dict]:
    """Every device in every case: raw curves and parameters for each way of measuring.
    contacts, by device label, adds runs with the contact resistance found in the layout."""
    jobs, keys = [], []
    opened = {}
    for case in cases:
        for s in duts:
            jobs.append(bare_job(cfg, s, case)); keys.append((case, s.index, "bare"))
            for how in (("pad", "kelvin") if pad else ("kelvin",)):
                jobs.append(mux_job(cfg, s, case, how == "kelvin" and holds(s, case))); keys.append((case, s.index, how))
            o = (case, array.column_open(cfg, s).index, s.unit.source)
            if o not in opened:
                opened[o] = 1
                jobs.append(open_job(cfg, s, case)); keys.append(o)
            if contacts and case == CASES[0]:
                bench.CONTACTS[cfg.name] = {s.index: contacts[s.label]}
                jobs.append(mux_job(cfg, s, case, True)); keys.append((case, s.index, "layout"))
                del bench.CONTACTS[cfg.name]
    with ThreadPoolExecutor(workers or os.cpu_count()) as pool:
        res = dict(zip(keys, pool.map(solve, jobs)))
    rows = []
    vdd = cfg.supplies.vdd
    for case in cases:
        for s in duts:
            base, _ = bench.settled(res[case, array.column_open(cfg, s).index, s.unit.source]["open"])
            get = lambda how: res.get((case, s.index, how))
            ways = {"bare": curves(s, get("bare"), "bare", vdd),
                    "kelvin": curves(s, get("kelvin"), "kelvin", vdd),
                    "corrected": curves(s, get("kelvin"), "kelvin", vdd, base)}
            if get("pad"):
                ways["pad"] = curves(s, get("pad"), "pad", vdd)
            if get("layout"):
                ways["layout"] = curves(s, get("layout"), "kelvin", vdd, base)
            u = s.unit.spec
            row = dict(slot=s.index, label=s.label, kind=u.type, model=u.model, w=u.w, l=u.l, case=case,
                       params={k: params(s, c) for k, c in ways.items()},
                       curves={k: {n: [a.tolist() for a in t] for n, t in c.items()} for k, c in ways.items()})
            if s.unit.has_gate:
                row["bsim"] = model_values(get("bare"))
            rows.append(row)
    return rows


def duts_of(cfg) -> list:
    return [s for s in array.slots(cfg) if s.unit.spec.type in ("fet", "res")]


def contacts_by_label(cfg) -> dict[str, tuple[float, float]]:
    """Resistance between sense taps and device in the layout. It belongs to the drawn
    cell, so any copy of the same device will do."""
    wires = json.loads((DATA / "postlayout.json").read_text())["wires"][cfg.name]["all"]
    return {s.label: (w["k_drain"], w["k_source"]) for s in duts_of(cfg) if (w := wires.get(str(s.index)))}


def save(name: str, rows: list[dict]) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / f"{name}.json").write_text(json.dumps(rows) + "\n")


def run() -> None:
    """The 20-slot array, every FET and resistor."""
    cfg = config.load(ROOT / "configs" / "default.yaml")
    rows = []
    for case in CASES:
        rows += measure(cfg, duts_of(cfg), [case], contacts_by_label(cfg))
        save("extract", rows)
        print(case, "done", flush=True)


def run256() -> None:
    """Length series in the 256-slot array: every resistor, and the widest FETs."""
    cfg = config.load(ROOT / "configs" / "array256.yaml")
    first = {}
    for s in duts_of(cfg):
        if s.unit.spec.type == "res" or s.unit.spec.w == 5:
            first.setdefault(s.label, s)
    rows = []
    for kind in ("res", "fet"):
        rows += measure(cfg, [s for s in first.values() if s.unit.spec.type == kind], CASES[:1],
                        contacts_by_label(cfg), pad=False)
        save("extract256", rows)
        print(kind, "done", flush=True)


# ------------------------------------------------------------------ judgement
# Assumed instrument, one standard deviation: a bench SMU averaging over one or more power line cycles.
I_REL, I_ABS, V_ABS = 5e-4, 1e-12, 1e-4
VOLTS = ("vt_gm", "vt_cc", "vt_sat")
ABSOLUTE = VOLTS + ("ioff",)  # Ioff may be far below what can be read, so a ratio says little
NAMES = {
    "vt_gm": "Vt, tangent at peak gm", "vt_cc": "Vt, constant current, low VDS",
    "vt_sat": "Vt, constant current, VDS = 1.8 V", "dibl": "DIBL", "swing": "Subthreshold swing",
    "beta": "Peak gm / VDS", "ron": "Ron at VGS = 1.8 V", "ion": "Ion", "gds": "gds, mean over 1.2 to 1.8 V",
    "ioff": "Ioff", "r": "Resistance"}
# Largest error accepted against the same extraction on the ideally biased bare device. Relative, but
# in V for the voltages.
LIMITS = dict(vt_gm=2e-3, vt_cc=2e-3, vt_sat=2e-3, dibl=0.05, swing=0.02, beta=0.01, ron=0.01,
              ion=0.01, gds=0.03, r=0.005)


def arrays(row: dict, how: str) -> dict:
    return {n: tuple(np.array(a) for a in t) for n, t in row["curves"][how].items()}


def error(name: str, got: float, want: float) -> float:
    e = got - want if name in ABSOLUTE else got / want - 1
    return abs(e) if np.isfinite(e) else float("inf")


def reevaluate(cfg, rows: list[dict]) -> None:
    """Parameters again from the stored curves, so that extract.py can change without new runs."""
    slots = array.slots(cfg)
    for r in rows:
        r["params"] = {k: params(slots[r["slot"]], arrays(r, k)) for k in r["curves"]}


def scatter(slot, row: dict, n: int = 200) -> dict[str, float]:
    """Root mean square change of each parameter when the assumed instrument reads the raw current,
    the open slot and the sense voltages."""
    rng = np.random.default_rng(1)
    raw, cor = arrays(row, "kelvin"), arrays(row, "corrected")
    read = lambda i: i * (1 + I_REL * rng.standard_normal(i.shape)) + I_ABS * rng.standard_normal(i.shape)
    got = []
    for _ in range(n):
        c = {k: (x, read(raw[k][1]) - read(raw[k][1] - i), v + V_ABS * rng.standard_normal(v.shape))
             for k, (x, i, v) in cor.items()}
        with np.errstate(all="ignore"):
            got.append(params(slot, c))
    out = {}
    for k in got[0]:
        v = np.array([g[k] for g in got])
        good = np.isfinite(v)
        # A parameter that often cannot be extracted at all has no usable scatter
        e = np.array([error(k, x, row["params"]["corrected"][k]) for x in v[good]])
        out[k] = float(np.sqrt((e**2).mean())) if good.mean() > 0.95 else float("inf")
    return out


def show(name: str, e: float) -> str:
    if not np.isfinite(e):
        return "fails"
    if name in VOLTS:
        return f"{1e3 * e:.2f} mV"
    if name == "ioff":
        return f"{1e12 * e:.3g} pA"
    return f"{100 * e:.3g} %" if e < 10 else "> 1000 %"


def cond(case) -> str:
    return f"{case[0].upper()} {case[1]} °C"


def report() -> None:
    cfg = config.load(ROOT / "configs" / "default.yaml")
    rows = json.loads((DATA / "extract.json").read_text())
    reevaluate(cfg, rows)
    slots = array.slots(cfg)
    cases = list(dict.fromkeys(tuple(r["case"]) for r in rows))
    for r in rows:
        r["scatter"] = scatter(slots[r["slot"]], r)
    out = ["# DC parameter extraction", "",
           "Parameters extracted from simulated pad readings, against the same extraction on the bare device "
           "with ideal sources. Written by `sim/extract.py`. SPICE models only, no mismatch.", "",
           "The recommended measurement lets the SMU hold VDS at the sense pads and subtracts the baseline slot of "
           "the same column. Every entry is the largest error of all devices.", ""]
    names = [n for n in NAMES if any(n in r["params"]["bare"] for r in rows)]
    # Largest error of the devices in rs
    worst = lambda n, how, rs: max(error(n, r["params"][how][n], r["params"]["bare"][n]) for r in rs if n in r["params"]["bare"])
    out += ["## Recommended measurement", "", "| Parameter | Limit | " + " | ".join(cond(c) for c in cases) + " |",
            "|---|---|" + "---|" * len(cases)]
    for n in names:
        cells = []
        for c in cases:
            e = worst(n, "corrected", [r for r in rows if tuple(r["case"]) == c])
            cells.append(show(n, e) + ("" if e <= LIMITS.get(n, np.inf) else " ✗"))
        out.append(f"| {NAMES[n]} | {show(n, LIMITS[n]) if n in LIMITS else "none"} | " + " | ".join(cells) + " |")
    missed = [f"{r['label']} at {cond(r['case'])}: {NAMES[n].lower() if n != 'dibl' else 'DIBL'} {show(n, e)}" for r in rows for n in r["params"]["bare"]
              if (e := error(n, r["params"]["corrected"][n], r["params"]["bare"][n])) > LIMITS.get(n, np.inf)]
    out += ["", "Outside the limit (✗): " + ("; ".join(missed) or "none") + ".", "",
            "Ioff has no limit because it is far below the leakage of the array for most devices. Its row shows the "
            "current error, so an Ioff ten times larger can be read to 10 %."]
    out += ["", "## What each precaution is worth", "",
            "Pad: the wanted voltages are put on the pads, nothing is subtracted. Sense: VDS is held at the sense pads. "
            "Contacts: the recommended measurement with the contact resistance of the drawn device cell added, "
            "which no sense tap can remove.", "",
            "At 27 °C and below, most of the leakage seen here comes from the resistor of 1 TΩ or more that the simulation puts on every "
            "node to converge, so the leakage part of the pad and sense columns is too high there. At 125 °C the "
            "transistors dominate.", "",
            "The sense loop does not converge with a PMOS below W/L = 10 at -40 °C. There the pads get the plain voltages and the sensed "
            "VDS, less than 5 mV lower, is used in the extraction instead.", "",
            "| Parameter | " + " | ".join(f"Pad, {cond(c)} | Sense, {cond(c)}" for c in (cases[0], cases[-1]))
            + f" | Contacts, {cond(cases[0])} |", "|---|" + "---|" * 5]
    for n in names:
        cells = [show(n, worst(n, how, [r for r in rows if tuple(r["case"]) == c]))
                 for c in (cases[0], cases[-1]) for how in ("pad", "kelvin")]
        cells.append(show(n, worst(n, "layout", [r for r in rows if "layout" in r["params"]])))
        out.append(f"| {NAMES[n]} | " + " | ".join(cells) + " |")
    out += ["", "## Scatter from the instrument", "",
            f"Root mean square change, worst device. Assumes {100 * I_REL:g} % of the reading plus {1e12 * I_ABS:g} pA on every "
            f"current and {1e3 * V_ABS:g} mV on every sensed voltage. This is an assumption, not a data sheet.", "",
            "| Parameter | " + " | ".join(cond(c) for c in cases) + " |", "|---|" + "---|" * len(cases)]
    for n in names:
        out.append(f"| {NAMES[n]} | " + " | ".join(
            show(n, max(r["scatter"][n] for r in rows if tuple(r["case"]) == c and n in r["scatter"])) for c in cases) + " |")
    out += method_section(rows)
    if (DATA / "extract256.json").exists():
        out += series_section()
    (ROOT / "reports" / "extraction.md").write_text("\n".join(out) + "\n")


def method_section(rows: list[dict]) -> list[str]:
    """The method itself, without the array: extraction on the bare device against the
    values that the model reports for the same bias."""
    out = ["", "## The method against the model", "",
           "Bare devices, first condition. The Vt offsets are differences of definition, not errors. An extracted Vt "
           "should be compared only with a Vt extracted the same way.", "",
           "| Device | Vt in the model, low VDS | Tangent minus model | Constant current minus model | "
           "Peak gm / model | gds / model |", "|---|---|---|---|---|---|"]
    for r in rows:
        if r["case"] == rows[0]["case"] and "bsim" in r:
            p, m = r["params"]["bare"], r["bsim"]
            out.append(f"| {r['label']} | {m['vth']:.3f} V | {1e3 * (p['vt_gm'] - m['vth']):+.0f} mV | "
                       f"{1e3 * (p['vt_cc'] - m['vth']):+.0f} mV | {p['beta'] / m['beta']:.4f} | {p['gds'] / m['gds']:.4f} |")
    return out


def total_r(rows: list[dict], how: str, drive: float) -> np.ndarray:
    """VDS/ID of each FET at a gate voltage of drive above its own Vt."""
    out = []
    for r in rows:
        x, i, v = arrays(r, how)["lin"]
        g = np.interp(r["params"][how]["vt_gm"] + drive, x, i / v)
        out.append(1 / g)
    return np.array(out)


def series_section() -> list[str]:
    """Length series of the 256-slot array."""
    cfg = config.load(ROOT / "configs" / "array256.yaml")
    rows = json.loads((DATA / "extract256.json").read_text())
    reevaluate(cfg, rows)
    slots = array.slots(cfg)
    ways = {"bare": "bare", "corrected": "through the array", "layout": "plus cell contacts"}
    out = ["", "## Length series, 256 slots", "", f"{cond(rows[0]['case'])}, simulated with only the units of the selected column in place. Resistors at four lengths. "
           "Scatter is for one copy of each length with the instrument assumed above.", "",
           "| Resistor | Quantity | " + " | ".join(ways.values()) + " | Scatter |", "|---|---|" + "---|" * (len(ways) + 1)]
    rng = np.random.default_rng(1)
    for model in dict.fromkeys(r["model"] for r in rows if r["kind"] == "res"):
        rs = sorted((r for r in rows if r["model"] == model), key=lambda r: r["l"])
        l = np.array([r["l"] for r in rs])
        width = float(model[-4:].replace("p", "."))
        got = {h: extract.length_series(l, np.array([r["params"][h]["r"] for r in rs]), width) for h in ways}
        rel = np.array([scatter(slots[r["slot"]], r)["r"] for r in rs])
        rr = np.array([r["params"]["corrected"]["r"] for r in rs])
        mc = np.std([extract.length_series(l, rr * (1 + rel * rng.standard_normal(len(l))), width) for _ in range(500)], axis=0)
        for j, (name, unit) in enumerate((("sheet resistance", "Ω/sq"), ("both ends together", "Ω"))):
            out.append(f"| {model} | {name} | " + " | ".join(f"{got[h][j]:.1f} {unit}" for h in ways) + f" | {mc[j]:.1f} {unit} |")
    out += ["", "The resistor models contain an end resistance and a body that change with voltage. The values here are those "
            "at zero bias, so they differ from the numbers in the model files (for res_high_po_0p35: 389.3 Ω/sq and 590 Ω)."]
    fets = [r for r in rows if r["kind"] == "fet"]
    if fets:
        worst = {n: max(error(n, r["params"]["corrected"][n], r["params"]["bare"][n]) for r in fets) for n in fets[0]["params"]["bare"]}
        out += ["", f"Largest errors of the {len(fets)} FETs through the 256-slot array: "
                + ", ".join(f"{NAMES[n]} {show(n, e)}" for n, e in worst.items()) + "."]
        out += ["", "Series resistance and length offset of the 5 µm wide FETs, from VDS/ID against drawn length at gate "
                "voltages 0.4 to 0.8 V above Vt. On the bare model the answer already depends on which lengths are used, because Vt "
                "and mobility change with length and the model is fitted in separate length ranges. "
                "**Do not use these two parameters.**", "",
                "| Model | Lengths | Series resistance, bare | Length offset, bare | Series resistance, array | Length offset, array |",
                "|---|---|---|---|---|---|"]
        for model in dict.fromkeys(r["model"] for r in fets):
            rs = sorted((r for r in fets if r["model"] == model), key=lambda r: r["l"])
            for pick in (rs, rs[:4], rs[3:]):
                l = np.array([r["l"] for r in pick])
                cells = []
                for how in ("bare", "corrected"):
                    lines = [np.polyfit(l, total_r(pick, how, d), 1) for d in (0.4, 0.5, 0.6, 0.7, 0.8)]
                    slope, rsd = np.polyfit(*np.array(lines).T, 1)
                    cells += [f"{rsd:.0f} Ω", f"{-1e3 * slope:.0f} nm"]
                out.append(f"| {model} | {l[0]:g} to {l[-1]:g} µm | " + " | ".join(cells) + " |")
    return out


if __name__ == "__main__":
    for name in sys.argv[1:] or ("run", "report"):
        globals()[name]()
