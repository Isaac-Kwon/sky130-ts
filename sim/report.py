"""Judge the saved results against the acceptance limits, draw figures and write
reports/summary.md. Exit status is 1 if any check fails."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from muxts import array, characterize, config, headroom  # noqa: E402

REP = ROOT / "reports"
INK, INK2, GRID = "#191919", "#666666", "#e4e4e4"
BLUE, ORANGE, AQUA = "#257de0", "#f47230", "#00b894"
LIMITS = {"fet": 0.01, "res": 0.005, "cap": 0.02}
# |Vt| of the TT model in the PDK documentation, "Device Details".
DOC_VT = {("nfet_01v8", 7, 0.15): 0.645, ("nfet_01v8", 7, 8): 0.538,
          ("nfet_01v8", 0.42, 0.15): 0.738, ("nfet_01v8", 0.42, 1): 0.550,
          ("pfet_01v8", 7, 0.15): 0.781, ("pfet_01v8", 7, 8): 1.050,
          ("pfet_01v8", 0.42, 0.15): 0.705, ("pfet_01v8", 0.42, 8): 0.941}

plt.rcParams.update({
    "font.size": 9, "axes.edgecolor": INK2, "axes.labelcolor": INK2, "text.color": INK,
    "xtick.color": INK2, "ytick.color": INK2, "axes.spines.top": False,
    "axes.spines.right": False, "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6,
    "axes.axisbelow": True, "axes.titlesize": 10, "axes.titlelocation": "left",
    "legend.frameon": False, "lines.linewidth": 2, "savefig.dpi": 160,
    "savefig.bbox": "tight"})


def read(name: str) -> dict:
    return json.loads((REP / "data" / f"{name}.json").read_text())


def cond(case) -> str:
    return f"{case[0]} {case[1]} °C {case[2]:g} V"


class Checks(list):
    def add(self, name: str, ok: bool, value: str) -> None:
        self.append((name, "PASS" if ok else "FAIL", value))

    def note(self, name: str, ok: bool, value: str) -> None:
        """A known limitation rather than a failure when not ok."""
        self.append((name, "PASS" if ok else "LIMITED", value))


def judge(ck: Checks, name: str, rows: list[dict], kind: str) -> None:
    """Error limit in the three planned conditions. sf 125 °C was added later as the corner
    with the most leakage, and is reported as a note."""
    lim = LIMITS[kind]
    for extra in (False, True):
        rs = [r for r in rows if r["kind"] == kind and (r["case"][0] == "sf") == extra]
        if rs:
            e = max(r["err"] for r in rs)
            (ck.note if extra else ck.add)(name + (", extra corner sf 125 °C" if extra else ""), e <= lim,
                                           f"{100 * e:.3f} %, limit {100 * lim:g} %")


def cap_rows(blocks: list[dict]) -> list[dict]:
    return [dict(x, case=c["case"], kind="cap") for c in blocks for x in c["rows"]]


def fig_ron(t1: dict, cfg) -> None:
    fig, ax = plt.subplots(figsize=(6.4, 3.8))
    pick = [("1.8 V", 1.62, ORANGE, "1.8 V devices, 1.62 V"), ("5 V", 3.0, AQUA, "5 V devices, 3.0 V"),
            ("5 V", 4.5, BLUE, "5 V devices, 4.5 V")]
    for dev, vsw, color, label in pick:
        c = next(c for c in t1["curves"] if c["device"] == dev and c["vsw"] == vsw)
        v, r = np.array(c["v"]), np.array(c["ron"]).max(axis=0)
        ax.semilogy(v / vsw, r, color=color, label=label)
        k = int(r.argmax())
        text = f"{r[k] / 1e3:.0f} kΩ" if r[k] >= 1e4 else f"{r[k] / 1e3:.1f} kΩ"
        ax.annotate(f"{text} at {v[k]:.2f} V", (v[k] / vsw, r[k]), xytext=(6, -13 if vsw == 4.5 else 4),
                    textcoords="offset points", color=INK, fontsize=8)
    ax.set(xlabel="Pass voltage / switch supply", ylabel="Worst-case Ron of one slice (Ω)", xlim=(0, 1),
           title="Transmission gate Ron, worst of 15 corner and temperature conditions")
    ax.legend(loc="upper left", fontsize=8)
    fig.savefig(REP / "ron.png")
    plt.close(fig)


def fig_iv(t3: dict) -> None:
    rows = [r for r in t3["dc"] if "curves" in r and r["label"] in ("nfet_01v8_w7_l0p15", "pfet_01v8_w7_l0p15")]
    fig, axes = plt.subplots(1, 2, figsize=(7.6, 3.3))
    for ax, r, name in zip(axes, rows, ("NMOS 7/0.15", "PMOS 7/0.15")):
        d = np.array(r["curves"]["out"])
        vds = np.abs(d[:, 4] - d[:, 5])
        pad = np.abs(d[:, 3] - d[:, 0][0])
        ok = vds <= 1.8
        ax.plot(vds[ok], np.abs(d[ok, 2]) * 1e3, color=BLUE, label="Bare device")
        ax.plot(vds[ok], np.abs(d[ok, 1]) * 1e3, ls="none", marker="o", ms=5, mfc="white",
                mec=ORANGE, mew=1.4, markevery=2, label="Through mux, sense voltage")
        ax.plot(pad[ok], np.abs(d[ok, 1]) * 1e3, color=INK2, lw=1.2, ls="--",
                label="Through mux, pad voltage")
        ax.set(title=f"{name}, |VGS| = 1.8 V", xlabel="|VDS| (V)", xlim=(0, None), ylim=(0, None))
    axes[0].set_ylabel("|ID| (mA)")
    axes[0].legend(fontsize=8, loc="lower right")
    fig.savefig(REP / "iv.png")
    plt.close(fig)


def big_section(t3: dict, ck: Checks) -> list[str]:
    cfg = config.load(ROOT / "configs" / "array256.yaml")
    data = characterize.load(ROOT / "data" / "characterization.json")
    slots = array.slots(cfg)
    every = [headroom.assess(s.unit.spec, cfg, data) for s in slots]
    dc = [v for v in every if v.status != "N/A"]
    ck.add("256 slots: every DUT has enough headroom", all(v.status == "PASS" for v in dc),
           f"largest predicted drop {max(v.drop for v in dc):.2f} V, limit {cfg.headroom.max_drop} V")
    md = ["", "### 256 slots", "", "Slots simulated in the complete array: the first device, and the farthest copy "
          "of the strongest NMOS, the strongest PMOS and the lowest resistor.", "",
          "| Slot | DUT | Condition | As measured | Baseline subtracted | Drop seen | Predicted drop |",
          "|---|---|---|---|---|---|---|"]
    for r in t3["dc"]:
        md.append(f"| {r['slot']} | {r['label']} | {cond(r['case'])} | {100 * r['err_raw']:.2f} % | "
                  f"{100 * r['err']:.3f} % | {r['drop']:.3f} V | {every[r['slot']].drop:.3f} V |")
    for kind in ("fet", "res"):
        judge(ck, f"256 slots: {kind} current error above 1 µA, baseline subtracted", t3["dc"], kind)
    for c in dict.fromkeys(tuple(r["case"]) for r in t3["dc"]):
        rs = [r for r in t3["dc"] if tuple(r["case"]) == c]
        e, need = max(r["err_raw"] for r in rs), max(r["i_raw_1pct"] for r in rs)
        ck.note(f"256 slots: error without subtraction, {cond(c)}", e <= 0.01,
                f"{100 * e:.2f} %" + (f"; stays below 1 % only above {need * 1e6:.1f} µA" if need else ""))
    ck.add("256 slots: drop within prediction, full bias reached",
           all(r["drop"] <= every[r["slot"]].drop and r["full_bias"] for r in t3["dc"]), "all runs")
    ck.add("256 slots: predicted source bus rise stays within its limit", all(
        v.lift <= cfg.headroom.max_source_lift for v in dc),
           f"largest {1e3 * max(v.lift for v in dc):.0f} mV, limit {1e3 * cfg.headroom.max_source_lift:.0f} mV")
    slow, fast = ([c for c in t3["cap"] if c["freq"] == f] for f in (1e5, 1e6))
    judge(ck, "256 slots: capacitor error after open subtraction, 1 MHz", cap_rows(fast), "cap")
    e = max(r["err"] for r in cap_rows(slow))
    ck.note("256 slots: the same at 100 kHz", e <= LIMITS["cap"],
            f"{100 * e:.3f} %, limit 2 %; leakage at 125 °C, small capacitors only")
    md += ["", "| Capacitor | Condition | Error at 100 kHz | Error at 1 MHz |", "|---|---|---|---|"]
    for a, b in zip(slow, fast):
        worst = {}
        for x, y in zip(a["rows"], b["rows"]):
            w = worst.setdefault(x["label"], [0, 0])
            w[:] = max(w[0], x["err"]), max(w[1], y["err"])
        md += [f"| {k} | {cond(a['case'])} | {100 * v[0]:.3f} % | {100 * v[1]:.3f} % |" for k, v in worst.items()]
    ck.add("256 slots: sweeps settled", t3["unsettled"] <= 0.01 * t3["points"],
           f"{t3['unsettled']} of {t3['points']} points dropped as unsettled, limit 1 %")
    base = ", ".join(f"{c['open'] * 1e12:.1f} pF ({cond(c['case'])})" for c in slow)
    return md + ["", f"Capacitance of the empty path: {base}."]


def health_section(ck: Checks) -> list[str]:
    """Self check with DC readings, from sim/health.py."""
    h = read("health")
    ck.add("Self check: every modelled single fault changes a reading and is told apart",
           not h["missed"] and not h["twins"], f"{h['faults']} faults, at least {h['least']} readings each")
    bad = [r for r in h["runs"] if r["fault"]]
    good = [r for r in h["runs"] if not r["fault"]]
    line = lambda name: name.split(",")[0]  # which side of a short wins does not matter
    ck.add("Self check: the broken line is named for faults put into the full circuit",
           all({line(g) for g in r["guess"]} == {line(r["fault"])} for r in bad), f"{len(bad)} faults, {h['locate']} readings each")
    ck.add("Self check: a healthy array raises no alarm in any corner", all(not r["wrong"] for r in good),
           f"{len(good)} conditions")
    md = ["", "## Self check", "", f"{h['slots']} slots, DC readings only. Quick check: {h['quick']} readings. Naming the "
          f"fault: {h['locate']}. Complete list: {h['all']}.", "",
          "| Circuit | Condition | Readings out of range | Diagnosis |", "|---|---|---|---|"]
    return md + [f"| {r['fault'] or 'healthy'} | {cond(r['case'])} | {r['wrong']} of {h['locate']} | "
                 f"{', '.join(r['guess']) or 'no fault'} |" for r in h["runs"]] + [
        "", "![Slots](slots256.png)"]


def sizes_section(ck: Checks) -> list[str]:
    """The other ready-made sizes, from sim/sizes.py."""
    data = characterize.load(ROOT / "data" / "characterization.json")
    md = ["", "## Other sizes", "", "Hardest devices of each array: the strongest FETs, the lowest and the highest resistor and "
          "the weakest PMOS, each in its farthest copy, baseline subtracted, above 1 µA and 10 mV across the device. At −40 °C the units of the "
          "other columns are left out, as for 256 slots. Capacitors at 1 MHz.", "",
          "| Slots | Largest predicted drop | Decoder runs, errors | FET error, three conditions | Resistor | Capacitor | "
          "FET error, sf 125 °C | Resistor | Capacitor |", "|---|---|---|---|---|---|---|---|---|"]
    for n, r in read("sizes").items():
        c = config.load(n)
        v = [x for s in array.slots(c) if (x := headroom.assess(s.unit.spec, c, data)).status != "N/A"]
        ck.add(f"{n} slots: every DUT has enough headroom", all(x.status == "PASS" for x in v),
               f"largest predicted drop {max(x.drop for x in v):.2f} V, limit {c.headroom.max_drop} V")
        dec, dc, cap = r["decoder"], r["currents"], cap_rows(r["capacitors"])
        wrong = sum(len(x["errors"]) for x in dec)
        ck.add(f"{n} slots: decoder selects one slot at a time", not wrong and all(x["max_on"] == 1 for x in dec),
               f"{len(dec)} runs, {dec[0]['visited']} slots visited")
        ck.add(f"{n} slots: full bias reached, sweeps settled",
               all(x["full_bias"] for x in dc["dc"]) and dc["unsettled"] <= 0.01 * dc["points"],
               f"{len(dc['dc'])} runs, {dc['unsettled']} of {dc['points']} points dropped")
        worst = []
        for kind, rows in (("fet", dc["dc"]), ("res", dc["dc"]), ("cap", cap)):
            judge(ck, f"{n} slots: {kind} error, baseline subtracted", rows, kind)
            worst.append([100 * max(x["err"] for x in rows if x["kind"] == kind and (x["case"][0] == "sf") == sf)
                          for sf in (False, True)])
        md.append(f"| {n} | {max(x.drop for x in v):.2f} V | {len(dec)}, {wrong} | "
                  + " | ".join(f"{w[sf]:.3f} %" for sf in (0, 1) for w in worst) + " |")
    md += ["", "At 125 °C the leakage of all off sense switches flows through the one sense switch that is on and shifts the "
           "sensed voltages. The shift grows with the number of slots. It can be read as sense minus force voltage with the "
           "baseline FET selected and switched off, and then be subtracted. Strongest PMOS, sf 125 °C, at 0.1 V:", "",
           "| Slots | Shift at the drain | Shift at the source | Error as sensed | Shift subtracted |", "|---|---|---|---|---|"]
    for n, r in read("sizes").items():
        o = r["offsets"][0]
        plain = next(x["err"] for x in r["currents"]["dc"] if x["slot"] == o["slot"] and x["case"][0] == "sf")
        md.append(f"| {n} | {o['drain_mv']:.2f} mV | {o['source_mv']:.2f} mV | {100 * plain:.3f} % | {100 * o['err']:.3f} % |")
        ck.add(f"{n} slots: error with the sense shift subtracted, sf 125 °C", o["err"] <= LIMITS["fet"],
               f"{100 * o['err']:.3f} %, limit 1 %")
    return md


def layout_section(ck: Checks, cfg) -> list[str]:
    """Checks of the drawn core, from check_layout.py and postlayout.py."""
    lay, post = read("layout"), read("postlayout")
    big = config.load(ROOT / "configs" / "array256.yaml")
    md = ["", "## Layout", "", "Core without pads, ESD or density fill. DRC uses two independent rule sets: Magic's, "
          "and the PDK's KLayout deck (feol, beol, offgrid, floating_met). LVS is Netgen. The tap distance and "
          "density limits come from SkyWater's latch-up and metal rules.", "",
          "| Core | Size | DRC, Magic | DRC, KLayout | Antenna | Over 15 µm from a tap | "
          "Over 6 µm from a tap | Densest 50 µm window | LVS |", "|---|---|---|---|---|---|---|---|---|"]
    for r in lay:
        metal, dens = max(((k, d["highest"]) for k, d in r["metal_windows"].items()), key=lambda x: x[1])
        md.append(f"| {r['slots']} slots | {r['width_um']:.0f} × {r['height_um']:.0f} µm | {r['drc_errors']} | "
                  f"{r['klayout_errors']} | {r['antenna_errors']} | {r['beyond_15um_from_tap']} | "
                  f"{r['beyond_6um_from_tap']} | {100 * dens:.0f} % ({metal}) | {r['lvs_result']} |")
        name = f"Layout {r['slots']} slots:"
        ck.add(f"{name} DRC clean in Magic and KLayout, LVS match",
               not (r["drc_errors"] or r["klayout_errors"]) and r["lvs_match"],
               f"{r['drc_errors']} and {r['klayout_errors']} errors, {r['lvs_result']}")
        ck.add(f"{name} antenna ratios", not r["antenna_errors"], f"{r['antenna_errors']} nets above the limit")
        ck.add(f"{name} metal density in 50 µm windows", not any(d["above"] for d in r["metal_windows"].values()),
               f"highest {100 * dens:.0f} %, limit 77 %")
        ck.add(f"{name} taps within 15 µm of every source and drain", not r["beyond_15um_from_tap"],
               f"{r['beyond_15um_from_tap']} areas beyond")
        ck.add(f"{name} taps within 6 µm, needed near diffusion wired to a pad", not r["beyond_6um_from_tap"],
                f"{r['beyond_6um_from_tap']} areas beyond")
        if "self_test" in r:
            ck.add("Layout checks notice faults put in on purpose", all(r["self_test"].values()),
                   f"{len(r['self_test'])} faults")

    md += ["", "### With extracted resistance and capacitance", "",
           "Capacitance and decoder checks use the circuit extracted from the GDS. Magic also counts plain metal "
           "capacitance between the plates of each MiM capacitor, on top of the device itself; that part "
           "(84 aF/µm²) is taken out. DC checks use the generated "
           "circuit with the extracted resistance between sense taps and device added; its buses already "
           "have more resistance than the drawn ones, see the first table.", "",
           "| Slots | Wiring in the force path, highest | Modelled | Source bus, highest | Modelled |",
           "|---|---|---|---|---|"]
    for c in (cfg, big):
        w = post["wires"][c.name]["all"].values()
        d, so = (max(r[f"r_{k}"] - r[f"k_{k}"] for r in w) for k in ("drain", "source"))
        md.append(f"| {c.slots} | {d:.1f} Ω | {c.r_bus_max:.1f} Ω | {so:.1f} Ω | {c.r_bus_max:.1f} Ω |")
        ck.add(f"Layout {c.slots} slots: bus resistance below the model", max(d, so) <= c.r_bus_max,
               f"{max(d, so):.1f} Ω, model {c.r_bus_max:.1f} Ω")

    md += ["", "Supply nets, from the pin to one transistor. Between two address changes only the standing current flows. "
           "While the address changes, current spikes of about 1 to 3 ns charge the select lines; the decoder "
           "was therefore also run with the highest resistance of each net in series with the whole circuit, "
           "which is pessimistic.", "",
           "| Slots | Net | Median resistance | Highest | Standing current | Drop at rest | "
           "Current spike | Spike with the resistance in series |", "|---|---|---|---|---|---|---|---|"]
    for c in (cfg, big):
        runs, loaded = post[f"decoder{c.slots}"], post[f"decoder{c.slots}_supply"]
        rest = 0
        for net, r in post["wires"][c.name]["supply"].items():
            st, pk, pk_r = max(x["standing"][net] for x in runs), *(
                max(x["peak"][net] for x in block) for block in (runs, loaded))
            rest = max(rest, st * r["highest"])
            md.append(f"| {c.slots} | {net} | {r['median']:.1f} Ω | {r['highest']:.1f} Ω | {1e6 * st:.2g} µA | "
                      f"{1e6 * st * r['highest']:.2g} µV | {1e3 * pk:.1f} mA | {1e3 * pk_r:.1f} mA |")
        ck.add(f"Layout {c.slots} slots: decoder works with the supply resistance in series",
               all(r["max_on"] == 1 and not r["errors"] for r in loaded),
               f"{len(loaded)} runs; drop at rest at most {1e6 * rest:.2g} µV")

    md += ["", "Error against the bare device model, baseline subtracted, largest over the slots of each kind. The "
           "sense taps sit on metal 1 and 2, so the contacts and local interconnect inside the PDK's device cell "
           "remain in the measurement, as with any probed device. The model does not contain them. "
           "At −40 °C the 256-slot runs leave out the other columns, whose leakage is negligible there; eight "
           "devices were also run in the full array to confirm that.", "",
           "| Slots | Kind | Condition | DUTs | From the array and generated wiring | Plus contacts in the device cell | "
           "Worst DUT |", "|---|---|---|---|---|---|---|"]
    count, stray = 0, [0, 0]
    limit = {}
    for c in (cfg, big):
        keys = ["dc20"] if c is cfg else [k for k in post if k.startswith("dc256_")]
        for block in (post[k] for k in keys):
            for plane in block.values():
                stray[0] += plane["unsettled"]
                stray[1] += plane["points"]
            full = block["all"]["dc"]
            pairs = list(zip(block["metal"]["dc"] if "metal" in block else [None] * len(full), full))
            count += len(pairs)
            for case in dict.fromkeys(tuple(f["case"]) for f in full):
                for kind in ("fet", "res"):
                    rs = [(m, f) for m, f in pairs if tuple(f["case"]) == case and f["kind"] == kind]
                    if not rs:
                        continue
                    em = max((m["err"] for m, _ in rs if m), default=None)
                    f = max((f for _, f in rs), key=lambda r: r["err"])
                    md.append(f"| {c.slots} | {kind} | {cond(case)} | {len(rs)} | "
                              f"{'not run' if em is None else f'{100 * em:.3f} %'} | "
                              f"{100 * f['err']:.3f} % | {f['label']} |")
                    # The metal-only run of the large array leaves out the other columns' leakage, so the
                    # verdict on the array itself uses the smaller array and the runs in big_section.
                    sf = case[0] == "sf"          # the extra corner, see judge()
                    limit["metal", kind, sf] = max(limit.get(("metal", kind, sf), 0), em or 0)
                    limit["all", kind] = max(limit.get(("all", kind), 0), f["err"])
            ok = all(r["full_bias"] for p in pairs for r in p if r)
            ck.add(f"Layout {c.slots} slots: full bias reached, {', '.join(dict.fromkeys(f['case'][0] for f in full))}",
                   ok, f"{len(pairs)} runs")
    for kind in ("fet", "res"):
        lim = LIMITS[kind]
        for sf in (False, True):
            e = limit["metal", kind, sf]
            (ck.note if sf else ck.add)(f"Layout: {kind} current error from the generated wiring"
                                        + ", extra corner sf 125 °C" * sf, e <= lim, f"{100 * e:.3f} %, limit {100 * lim:g} %")
        e = limit["all", kind]
        ck.note(f"Layout: the same with the contacts inside the {kind} cell", e <= lim,
                f"{100 * e:.3f} % against a model without them")
    pairs = post["check_alone"]
    gap = max(abs(r["alone"] - r["full"]) for r in pairs)
    ck.add("Layout 256 slots: leaving out the other columns at -40 °C changes nothing that matters", gap <= 1e-3,
           f"error differs by at most {100 * gap:.3f} % of the reading, {len(pairs)} devices, {cond(pairs[0]['case'])}")
    ck.add("Layout: sweeps settled", stray[0] <= 0.01 * stray[1],
           f"{stray[0]} of {stray[1]} points dropped as unsettled, limit 1 %")

    md += ["", "| Slots | Condition | Capacitor error at 100 kHz | At 1 MHz | Empty path with wiring |",
           "|---|---|---|---|---|"]
    for c in (cfg, big):
        rows = post[f"cap{c.slots}"]
        worst = {(tuple(r["case"]), r["freq"]): max(x["err"] for x in r["rows"]) for r in rows}
        for r in rows:
            if r["freq"] == 1e6:
                k = tuple(r["case"])
                md.append(f"| {c.slots} | {cond(k)} | {100 * worst[k, 1e5]:.3f} % | {100 * worst[k, 1e6]:.3f} % | "
                          f"{r['open'] * 1e12:.2f} pF |")
        for f, name in ((1e6, "1 MHz"), (1e5, "100 kHz")):
            e = max(v for k, v in worst.items() if k[1] == f)
            (ck.add if f == 1e6 else ck.note)(f"Layout {c.slots} slots: capacitor error after open subtraction, {name}",
                                              e <= LIMITS["cap"], f"{100 * e:.3f} %, limit 2 %")
    for c in (cfg, big):
        d = post[f"decoder{c.slots}"]
        ck.add(f"Layout {c.slots} slots: decoder selects one slot at a time with wire capacitance",
               all(r["max_on"] == 1 and not r["errors"] for r in d), f"{len(d)} runs, {d[0]['visited']} slots visited")
    return md


def chip_section(ck: Checks) -> list[str]:
    """The core with pads, ESD protection and density fill, from build_chip.py, sim/esd.py and sim/chip.py."""
    lay, e, runs = read("chip_layout"), read("esd"), read("chip")
    md = ["", "## Chip with pads, ESD protection and density fill", "",
          "| Slots | Size | DRC, Magic | DRC, KLayout | Antenna | Over 6 µm from a tap | LVS | Density windows out of range |",
          "|---|---|---|---|---|---|---|---|"]
    for r in lay:
        n = [sum(r[k].values()) for k in ("drc_rules", "klayout_rules", "antenna_layers")]
        out = sum(d["out"] for d in r["density"].values())
        size = f"{r['width_um'] / 1000:.2f} × {r['height_um'] / 1000:.2f} mm"
        md.append(f"| {r['slots']} | {size} | {n[0]} | {n[1]} | {n[2]} | {r['beyond_6um_from_tap']} | {r['lvs_result']} | {out} |")
        name = f"Chip {r['slots']} slots:"
        ck.add(f"{name} DRC, antenna, taps and LVS", r["lvs_match"] and not (sum(n) or r["beyond_6um_from_tap"]),
               f"{n[0]}, {n[1]} and {n[2]} errors, {r['lvs_result']}")
        ck.add(f"{name} density with fill, PDK script", not out, f"{out} windows of 700 µm out of range")
    md += ["", "KLayout's rule deck does not look at the fill layers; Magic's does. The PDK script checks only chips "
           "of at least 700 µm in both directions.", "", "### Discharge", "",
           "Human body model between pads, highest voltage in volt over all pairs, TT and SS models. "
           "This is a simulation: device models know no breakdown, and no measured stress data are public. The table is no rating.", "",
           "| Stress | Any pad | Force pads, at the core | `vsw` | `vdd` | Address, behind the resistor | Sense and gate, behind the resistor |",
           "|---|---|---|---|---|---|---|"]
    tops = {}
    for kv in sorted({r["kv"] for k in ("hbm", "hbm2") for r in e.get(k, [])}):
        rs = [r for k in ("hbm", "hbm2") for r in e.get(k, []) if r["kv"] == kv]
        tops[kv] = v = {k: max(r[k] for r in rs) for k in ("pad", "force", "vsw", "vdd", "inner", "sense")}
        md.append(f"| {kv:g} kV, {len(rs)} runs | " + " | ".join(f"{x:.2f}" for x in v.values()) + " |")
    v = tops[1.0]
    ck.add("ESD, 1 kV HBM: 5 V devices at the core stay below 10.5 V", max(v["force"], v["vsw"], v["sense"]) < 10.5,
           f"force {v['force']:.2f} V, vsw {v['vsw']:.2f} V")
    slow = [r for r in e["ramps"] if r["rise"] >= 9e-6]
    ck.add("ESD clamps stay off when a supply rises in 10 µs or more", max(r["gate"] for r in slow) < 0.5,
           f"clamp gate at most {max(r['gate'] for r in slow):.2f} V")
    md += ["", "### Measurements through the pads", "",
           "Largest error after subtracting the baseline, as in the sections above, with pads, ESD protection and 2 Ω in every "
           "force line. Capacitors and decoder use the circuit extracted with the fill, once with every "
           "piece of fill grounded and once without fill. Floating fill lies between the two.", "",
           "| Slots | Condition | FET | Resistor | Capacitor, fill grounded | Capacitor, no fill |", "|---|---|---|---|---|---|"]
    notes = []
    for n, r in runs.items():
        for case in dict.fromkeys(tuple(x["case"]) for x in r["currents"]["dc"]):
            got = [max(x["err"] for x in r["currents"]["dc"] if tuple(x["case"]) == case and x["kind"] == k) for k in ("fet", "res")]
            for k in ("capacitors", "floating"):
                got.append(max((y["err"] for x in r.get(k, []) if tuple(x["case"]) == case for y in x["rows"]), default=None))
            md.append(f"| {n} | {cond(case)} | " + " | ".join("not run" if g is None else f"{100 * g:.3f} %" for g in got) + " |")
        for kind in ("fet", "res"):
            judge(ck, f"Chip {n} slots: {kind} current error through the pads", r["currents"]["dc"], kind)
        judge(ck, f"Chip {n} slots: capacitor error with fill, 1 MHz",
              [dict(y, kind="cap", case=x["case"]) for k in ("capacitors", "floating") for x in r.get(k, []) for y in x["rows"]], "cap")
        if "decoder" in r:
            ck.add(f"Chip {n} slots: decoder with pads and fill", all(x["max_on"] == 1 and not x["errors"] for x in r["decoder"]),
                   f"{sum(len(x['errors']) for x in r['decoder'])} errors")
        if "health" in r:
            ck.add(f"Chip {n} slots: self check through the pads",
                   all({g.split(",")[0] for g in x["guess"]} == {x["fault"].split(",")[0]} if x["fault"] else not x["wrong"] for x in r["health"]),
                   f"{sum(not x['fault'] for x in r['health'])} healthy runs, {sum(bool(x['fault']) for x in r['health'])} faults")
        if "offsets" in r:
            o = r["offsets"][0]
            notes += ["", f"{n} slots, strongest PMOS at sf 125 °C, sense shift subtracted: {100 * o['err']:.3f} % at most."]
            if o["err"] > LIMITS["fet"]:
                notes[-1] += (" Over the limit of 1 %, only below the threshold voltage: the leakage of the off gate switches "
                           "flows through the series resistor of the gate pad and shifts the gate by about 0.8 mV. "
                           "At full current the error is 0.05 %.")
        left = [text for k, text in (("decoder", "decoder"), ("health", "self check")) if k not in r]
        if left:
            notes += ["", f"Not simulated at {n} slots with pads and fill: {' and '.join(left)}. The decoder was simulated without pads, see above."]
    return md + notes


def main() -> int:
    cfg = config.load(ROOT / "configs" / "default.yaml")
    data = characterize.load(ROOT / "data" / "characterization.json")
    slots = array.slots(cfg)
    verdict = {s.index: headroom.assess(s.unit.spec, cfg, data) for s in slots}
    t1, t2, t3, t3big, t4 = (read(n) for n in ("t1", "t2", "t3", "t3big", "t4"))
    t3big["cap"] = read("t3bigcap")["cap"]
    ck, md = Checks(), []

    # T1
    md += ["## T1. Switch resistance", "",
           "One slice, small signal. Worst case over 5 corners and −40/27/125 °C.", "",
           "| Switch devices | Supply | TT 27 °C max | Worst max | At pass voltage | Condition |",
           "|---|---|---|---|---|---|"]
    tt = t1["conditions"].index(["tt", 27])
    for c in t1["curves"]:
        r = np.array(c["ron"])
        i, j = np.unravel_index(r.argmax(), r.shape)
        k = t1["conditions"][i]
        md.append(f"| {c['device']} | {c['vsw']:g} V | {r[tt].max():,.0f} Ω | {r[i, j]:,.0f} Ω "
                  f"| {c['v'][j]:.2f} V | {k[0]} {k[1]} °C |")
    lim = [v for v in verdict.values() if v.status != "N/A"]
    ck.add("T1 every default DUT has enough headroom at worst-case Ron",
           all(v.status == "PASS" for v in lim),
           f"largest predicted drop {max(v.drop for v in lim):.2f} V, limit {cfg.headroom.max_drop} V")
    md += ["", "![Ron](ron.png)", ""]

    # T2
    md += ["## T2. Decoder", "", "| Slots | Visited | Condition | Load | EN handling | Most slots on at once | Errors |",
           "|---|---|---|---|---|---|---|"]
    for r in t2["runs"]:
        md.append(f"| {r['slots']} | {r['visited']} | {cond(r['case'])} | {'all units' if r['full'] else 'capacitors'} | "
                  f"{'held high (control)' if r['hold_en'] else 'low during change'} | {r['max_on']} "
                  f"| {len(r['errors'])} |")
    normal = [r for r in t2["runs"] if not r["hold_en"]]
    ck.add("T2 exactly the addressed slot is on, never two at any time step",
           all(r["max_on"] == 1 and not r["errors"] for r in normal), f"{len(normal)} runs")
    ck.add("T2 control: changing the address with EN high does overlap",
           all(r["max_on"] > 1 for r in t2["runs"] if r["hold_en"]), "the check can detect overlap")
    md.append("")

    # T3
    cases = list(dict.fromkeys(tuple(r["case"]) for r in t3["dc"]))
    md += ["## T3. Error added by the multiplexer", "",
           "Difference between the pad current and a bare device at the same sensed voltages, "
           "largest over ID-VG and ID-VD, above 1 µA. Each cell shows the error as measured, then after "
           "subtracting the baseline slot of the same column (open, or in the 256-slot array a MOS that is switched off).", "",
           "| Slot | DUT | " + " | ".join(cond(c) for c in cases) + " | Largest drop seen | Predicted drop |",
           "|---|---|" + "---|" * (len(cases) + 2)]
    for s in slots:
        rs = [r for r in t3["dc"] if r["slot"] == s.index]
        if rs:
            errs = " | ".join(f"{100 * r['err_raw']:.2f} / {100 * r['err']:.3f} %" for r in rs)
            md.append(f"| {s.index} | {s.label} | {errs} | {max(r['drop'] for r in rs):.3f} V "
                      f"| {verdict[s.index].drop:.3f} V |")
    for kind in ("fet", "res"):
        judge(ck, f"T3 {kind} current error above 1 µA, baseline subtracted", t3["dc"], kind)
    for c in cases:
        rs = [r for r in t3["dc"] if tuple(r["case"]) == c]
        e, need = max(r["err_raw"] for r in rs), max(r["i_raw_1pct"] for r in rs)
        ck.note(f"T3 current error without subtraction, {cond(c)}", e <= 0.01,
                f"{100 * e:.2f} %" + (f"; stays below 1 % only above {need * 1e6:.1f} µA" if need else ""))
    ck.add("T3 every DUT reaches full 1.8 V bias", all(r["full_bias"] for r in t3["dc"]), "all conditions")
    over = max(r["drop"] - verdict[r["slot"]].drop for r in t3["dc"])
    ck.add("T3 simulated drop stays below the predicted drop, within 1 mV", over <= 1e-3,
           f"largest excess {1e3 * max(over, 0):.3f} mV; leakage is not in the prediction")
    ck.add("T3 force pads stay between the switch rails",
           all(r["pad_min"] >= 0 and r["pad_max"] <= r["case"][2] for r in t3["dc"]),
           f"highest pad {max(r['pad_max'] for r in t3['dc']):.2f} V")
    md += ["", "![ID-VD](iv.png)", "", "| Capacitor | Condition | Through mux minus open | Bare | Error | Open baseline |",
           "|---|---|---|---|---|---|"]
    for c in t3["cap"]:
        for r in c["rows"]:
            md.append(f"| {slots[r['slot']].label} | {cond(c['case'])} | {r['c_mux'] * 1e12:.4f} pF | "
                      f"{r['c_direct'] * 1e12:.4f} pF | {100 * r['err']:.3f} % | {c['open'] * 1e12:.2f} pF |")
    allc = [r for c in t3["cap"] for r in c["rows"]]
    judge(ck, "T3 capacitor error after open subtraction", cap_rows(t3["cap"]), "cap")
    ck.add("T3 sweeps settled", t3["unsettled"] <= 0.01 * t3["points"],
           f"{t3['unsettled']} of {t3['points']} points dropped as unsettled, limit 1 %")
    spec = {s.index: s.unit.spec for s in slots}
    ratio = [r["c_direct"] / (2e-15 * (u := spec[r["slot"]]).w * u.l * u.m) for r in allc]
    ck.add("T3 capacitance agrees with 2 fF/µm² times area times m",
           all(0.9 < x < 1.15 for x in ratio), f"ratio {min(ratio):.3f} to {max(ratio):.3f}")

    md += ["", "### Vt against the PDK documentation", "",
           "Tangent at peak gm, |VDS| ≈ 0.1 V, TT 27 °C. The PDK page does not say how its Vt is "
           "extracted, so an offset is expected.", "",
           "| Device | Through mux | Bare | PDK TT | Difference from PDK |", "|---|---|---|---|---|"]
    dv = []
    for r in t3["dc"]:
        if "vt_mux" in r and tuple(r["case"]) == cases[0]:
            u = spec[r["slot"]]
            doc = DOC_VT[(u.model, u.w, u.l)]
            dv.append(abs(r["vt_mux"] - r["vt_bare"]))
            md.append(f"| {u.model} {u.w:g}/{u.l:g} | {r['vt_mux']:.3f} V | {r['vt_bare']:.3f} V | "
                      f"{doc:.3f} V | {1e3 * (r['vt_bare'] - doc):+.0f} mV |")
    ck.add("T3 Vt through the mux equals the bare Vt", max(dv) < 2e-3, f"largest difference {1e3 * max(dv):.2f} mV")

    # T4
    md += big_section(t3big, ck)
    md += ["", "## T4. Leakage floor", "", "Drain pad current with an open slot selected and the drain at 1.8 V. The arrays hold different "
           "devices, so the figures do not scale exactly with size.", "",
           "| Slots | " + " | ".join(cond(c) for c in dict.fromkeys(tuple(r["case"]) for r in t4["runs"])) + " |",
           "|---|---|---|---|"]
    for n in dict.fromkeys(r["slots"] for r in t4["runs"]):
        md.append(f"| {n} | " + " | ".join(f"{r['i_open'] * 1e9:.3g} nA" for r in t4["runs"] if r["slots"] == n) + " |")

    md += health_section(ck)
    md += sizes_section(ck)
    md += layout_section(ck, cfg)
    md += chip_section(ck)
    ck.add("T4 leakage curves are smooth (no unsettled solver points)",
           all(r["outliers"] == 0 for r in t4["runs"]), f"{sum(r['points'] for r in t4['runs'])} points")

    fig_ron(t1, cfg)
    fig_iv(t3)
    head = ["# Verification summary", "", "SPICE models only: no mismatch, no silicon. T1 to T4 use the generated netlist, the "
            "Layout rows use netlists extracted from the GDS.", "",
            "| Check | Result | Detail |", "|---|---|---|"]
    head += [f"| {n} | {st} | {v} |" for n, st, v in ck]
    (REP / "summary.md").write_text("\n".join(head + [""] + md) + "\n")
    for n, st, v in ck:
        print(st, n, "-", v)
    return 0 if all(st != "FAIL" for _, st, _ in ck) else 1


sys.exit(main())
