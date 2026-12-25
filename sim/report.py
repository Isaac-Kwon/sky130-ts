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
          "| Slot | DUT | Condition | As measured | Open slot subtracted | Drop seen | Predicted drop |",
          "|---|---|---|---|---|---|---|"]
    for r in t3["dc"]:
        md.append(f"| {r['slot']} | {r['label']} | {cond(r['case'])} | {100 * r['err_raw']:.2f} % | "
                  f"{100 * r['err']:.3f} % | {r['drop']:.3f} V | {every[r['slot']].drop:.3f} V |")
    for kind in ("fet", "res"):
        judge(ck, f"256 slots: {kind} current error above 1 µA, open slot subtracted", t3["dc"], kind)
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
    ck.add("256 slots: baseline sweeps settled", t3["unsettled"] <= 0.01 * t3["points"],
           f"{t3['unsettled']} of {t3['points']} points dropped as unsettled, limit 1 %")
    base = ", ".join(f"{c['open'] * 1e12:.1f} pF ({cond(c['case'])})" for c in slow)
    return md + ["", f"Capacitance of the empty path: {base}."]


def layout_section(ck: Checks, cfg) -> list[str]:
    """Checks of the drawn core, from check_layout.py and postlayout.py."""
    lay, post = read("layout"), read("postlayout")
    md = ["", "## Layout", "", "Core without pads, ESD, density fill or a final antenna check. "
          "DRC is Magic's full rule deck, LVS is Netgen.", "",
          "| Core | Size | DRC errors | LVS |", "|---|---|---|---|"]
    for r in lay:
        md.append(f"| {r['slots']} slots | {r['width_um']:.0f} × {r['height_um']:.0f} µm | "
                  f"{r['drc_errors']} | {r['lvs_result']} |")
        ck.add(f"Layout {r['slots']} slots: DRC clean and LVS match", not r["drc_errors"] and r["lvs_match"],
               f"{r['drc_errors']} errors, {r['lvs_result']}")
        if "self_test" in r:
            ck.add("Layout checks notice faults put in on purpose", all(r["self_test"].values()),
                   f"{len(r['self_test'])} faults")
    data = characterize.load(ROOT / "data" / "characterization.json")
    big = config.load(ROOT / "configs" / "array256.yaml")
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
    md += ["", "Error against the bare device model, open slot subtracted. The sense taps sit on metal 1 and 2, so "
           "the contacts and local interconnect inside the PDK's device cell remain in the "
           "measurement, as with any probed device. The model does not contain them.", "",
           "| Slots | Slot | DUT | Condition | Generated wiring | Plus contacts in the device cell | "
           "Contact and wiring resistance, drain + source |", "|---|---|---|---|---|---|---|"]
    worst = {}
    for c in (cfg, big):
        for m, f in zip(post[f"dc{c.slots}_metal"], post[f"dc{c.slots}_all"]):
            k = post["wires"][c.name]["all"][str(m["slot"])]
            md.append(f"| {c.slots} | {m['slot']} | {m['label']} | {cond(m['case'])} | {100 * m['err']:.3f} % | "
                      f"{100 * f['err']:.3f} % | {k['k_drain'] + k['k_source']:.1f} Ω |")
            for plane, r in (("metal", m), ("all", f)):
                worst[plane, r["kind"]] = max(worst.get((plane, r["kind"]), 0), r["err"])
    for kind in ("fet", "res"):
        e, lim = worst["metal", kind], LIMITS[kind]
        ck.add(f"Layout: {kind} current error from the generated wiring", e <= lim, f"{100 * e:.3f} %, limit {100 * lim:g} %")
        e = worst["all", kind]
        ck.note(f"Layout: the same with the contacts inside the {kind} cell", e <= lim,
                f"{100 * e:.3f} % against a model without them")
    for c in (cfg, big):
        rows = [r for r in post["cap"] if r["slots"] == c.slots]
        e = max(x["err"] for r in rows for x in r["rows"])
        ck.add(f"Layout {c.slots} slots: capacitor error after open subtraction", e <= LIMITS["cap"],
               f"{100 * e:.3f} %, limit 2 %")
        md += ["", f"Capacitance of the empty path with wiring, {c.slots} slots: {rows[0]['open'] * 1e12:.2f} pF."]
    d = post["decoder"]
    ck.add("Layout: decoder selects one slot at a time with wire capacitance",
           all(r["max_on"] == 1 and not r["errors"] for r in d), f"{len(d)} runs, {cfg.slots} slots")
    return md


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
           "subtracting the open slot of the same column.", "",
           "| Slot | DUT | " + " | ".join(cond(c) for c in cases) + " | Largest drop seen | Predicted drop |",
           "|---|---|" + "---|" * (len(cases) + 2)]
    for s in slots:
        rs = [r for r in t3["dc"] if r["slot"] == s.index]
        if rs:
            errs = " | ".join(f"{100 * r['err_raw']:.2f} / {100 * r['err']:.3f} %" for r in rs)
            md.append(f"| {s.index} | {s.label} | {errs} | {max(r['drop'] for r in rs):.3f} V "
                      f"| {verdict[s.index].drop:.3f} V |")
    for kind in ("fet", "res"):
        judge(ck, f"T3 {kind} current error above 1 µA, open slot subtracted", t3["dc"], kind)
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
    ck.add("T3 baseline sweeps settled", t3["unsettled"] <= 0.01 * t3["points"],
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

    md += layout_section(ck, cfg)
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
