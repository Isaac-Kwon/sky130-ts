"""Simulate the ESD protection (muxts/esd.py) by itself: human body model discharges between pads,
leakage, and whether the clamps stay off while the supplies ramp. Results go to reports/data/esd.json.

A SPICE model of a MOSFET or diode does not know when it burns or snaps back. The runs show the
voltages that the protection leaves for the core, not a rating.

usage: python sim/esd.py"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from muxts import config, esd, sim  # noqa: E402
from muxts.spice import render  # noqa: E402

DATA = ROOT / "reports" / "data"
KV = 1.0
R_BUS, R_LEAD = 0.4, 0.3        # ohm per pad column (vdd has the narrowest bus, 0.36) and from pad to diode
# (stressed pad, grounded pad). The other polarity is the pair the other way round.
ZAPS = [("df", "vss"), ("vss", "df"), ("df", "vsw"), ("vsw", "df"), ("sfp", "a9"), ("a9", "sfp"), ("a0", "en"),
        ("a0", "vss"), ("vss", "a0"), ("a0", "vdd"), ("vdd", "a0"), ("g", "vss"), ("vss", "g"),
        ("vsw", "vss"), ("vss", "vsw"), ("vdd", "vss"), ("vss", "vdd"), ("vsw", "vdd"), ("vdd", "vsw")]


def hbm_job(cfg, hot: str, cold: str, corner: str, r_bus: float = R_BUS, r_lead: float = R_LEAD,
            kv: float = KV) -> dict:
    """100 pF at kv through 1.5 kohm and 7.5 uH, which gives a rise time near 10 ns."""
    block = esd.protection(cfg, r_bus, r_lead)
    ports = " ".join({cold: "0"}.get(p, p) for p in block.ports)
    deck = f"""{render(block)}
Xesd {ports} esd_block
Chbm h 0 100p ic={kv * 1000:g}
Rhbm h h1 1500
Lhbm h1 {hot} 7.5u ic=0
Cstray {hot} 0 1p
""" + "\n".join(f"Rq_{p} {p} 0 1e9" for p in block.ports if p not in (hot, cold))
    watch = [p for p in block.ports if p != cold]
    zero = ".option cshunt=2e-14 method=gear reltol=0.003 abstol=1e-9 vntol=1e-5 itl4=100\n"
    # The core hangs on the supply nodes next to the supply pads.
    core = {"vsw_core": "v(xesd.vsw7)", "vdd_core": "v(xesd.vdd8)", "vss_core": "v(xesd.vss6)"}
    names = watch + list(core)
    expr = " ".join([f"v({p})" for p in watch] + list(core.values()))
    return dict(deck=sim.plain_diodes(zero + deck), corner=corner,
                control=f"tran 0.2n 600n uic\nwrdata a.data {expr}", names=names)


def hbm(cfg, zaps=ZAPS, corners=("tt", "ss"), kv: float = KV) -> list[dict]:
    todo = [(h, c, k) for h, c in zaps for k in corners]
    jobs = [hbm_job(cfg, *t, kv=kv) for t in todo]
    names = [j.pop("names") for j in jobs]
    out = []
    for (hot, cold, corner), n, r in zip(todo, names, sim.run_many(jobs)):
        v = dict(zip(n, r["a"][:, 1:].T))
        v[cold] = 0 * r["a"][:, 0]
        vss = v["vss_core"]
        peak = lambda x: float(abs(x - vss).max())
        force = [p for p in ("df", "sfn", "sfp")]
        out.append(dict(hot=hot, cold=cold, corner=corner, kv=kv, pad=peak(v[hot] - v[cold] + vss),
                        force=max(peak(v[p]) for p in force),
                        vsw=peak(v["vsw_core"]), vdd=peak(v["vdd_core"]),
                        inner=max(peak(v[p]) for p in v if p.endswith("_i") and p[0] in "ae"),
                        sense=max(peak(v[p]) for p in v if p.endswith("_i") and p[0] not in "ae"),
                        left=float(abs(v[hot][-1]))))
    return out


def ramps(cfg) -> list[dict]:
    """Supply of one clamp rising from 0 to its highest value in different times. on is the largest gate
    voltage of the big transistor, charge what flows from the supply beyond a slow ramp."""
    c = esd.clamp(cfg.pads.clamp_fingers)
    out, todo = [], [(k, t, rise) for k, t in (("tt", 27), ("ff", 125), ("ff", -40)) for rise in (1e-3, 1e-4, 1e-5, 1e-6)]
    top = cfg.supplies.vsw * (1 + cfg.supplies.vsw_tol)
    jobs = [dict(deck=f"{render(c)}\nXc s 0 {c.name}\nVs s 0 pwl(0 0 {rise} {top} {3 * rise + 1e-5} {top})\n",
                 control=f"tran {rise / 200:g} {3 * rise + 1e-5:g}\nwrdata a.data v(xc.trig) i(Vs)", corner=k, temp=t)
            for k, t, rise in todo]
    for (k, t, rise), r in zip(todo, sim.run_many(jobs)):
        a = r["a"]
        out.append(dict(corner=k, temp=t, rise=rise, gate=float(a[:, 1].max()), peak=float(-a[:, 2].min())))
    return out


def leakage(cfg) -> list[dict]:
    """At rest with the highest supplies: each supply, and the worst input or sense pad between 0 and its full
    voltage."""
    block, s = esd.protection(cfg), cfg.supplies
    hi, vdd = s.vsw * (1 + s.vsw_tol), s.vdd * 1.1
    out = []
    todo = [("tt", 27), ("tt", 125), ("ff", 125), ("sf", 125)]
    jobs = []
    for k, t in todo:
        volts = {"vsw": hi, "vdd": vdd, "vss": 0}
        deck = render(block) + f"\nXesd {' '.join(p if p != 'vss' else '0' for p in block.ports)} esd_block\n"
        deck += "\n".join(f"V_{p} {p} 0 {volts.get(p, vdd if p[0] in 'ae' else 2.8 if p in ('sfp', 'ss', 'ds', 'df') else 0)}"
                          for p in block.ports if p != "vss" and not p.endswith("_i"))
        jobs.append(dict(deck=sim.plain_diodes(deck), corner=k, temp=t, control="op\nprint " + " ".join(
            f"i(V_{p})" for p in ("vsw", "vdd", "df", "sfp", "sfn", "ds", "a0"))))
    for (k, t), r in zip(todo, sim.run_many(jobs)):
        out.append(dict(corner=k, temp=t, **{n[4:-1]: abs(v) for n, v in r.items()}))
    return out


def main() -> int:
    cfg = config.load("1024")
    res = dict(r_bus=R_BUS, r_lead=R_LEAD, hbm=hbm(cfg), ramps=ramps(cfg), leakage=leakage(cfg),
               hbm2=hbm(cfg, [("df", "vss"), ("vss", "df"), ("a0", "vss"), ("a9", "sfp"), ("vdd", "vss"), ("vsw", "vss")], ("ss",), 2.0))
    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / "esd.json").write_text(json.dumps(res, indent=1) + "\n")
    for part in ("hbm", "hbm2"):
        print(part, {k: round(max(r[k] for r in res[part]), 2) for k in ("pad", "force", "vsw", "vdd", "inner", "sense")})
    for r in res["ramps"] + res["leakage"]:
        print({k: float(f"{v:.3g}") if isinstance(v, float) else v for k, v in r.items()})
    return 0


if __name__ == "__main__":
    sys.exit(main())
