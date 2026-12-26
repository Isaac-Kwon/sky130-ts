"""Pads, ESD protection and density fill. No DRC and no simulator run."""
import re
from collections import Counter
from dataclasses import replace
from pathlib import Path

import pytest

from muxts import array, config, esd, sim, spice

ROOT = Path(__file__).resolve().parent.parent
SIZES = (64, 128, 256, 512, 1024)


def test_pads_sit_at_the_same_place_in_every_size():
    rows = {n: esd.pad_rows(config.load(str(n))) for n in SIZES}
    full = rows[1024]
    assert len(full[0]) == len(full[1]) == esd.COLUMNS
    for n, (upper, lower) in rows.items():
        assert upper == full[0]
        assert all(a == b or a == "vss" for a, b in zip(lower, full[1]))
        assert {*upper, *lower} == set(array.array(config.load(str(n))).ports)


def test_every_signal_pad_is_protected():
    c = config.load("256")
    block = esd.protection(c)
    kinds = {i.name: i for i in block.instances}
    for net in array.array(c).ports:
        if net == "vss":
            continue
        assert f"Xd_{net}" in kinds
        assert (f"Xi_{net}" in kinds) == esd.filtered(net)
    assert not any(esd.filtered(n) for n in esd.FORCE)
    clamps = Counter(i.nets[0] for n, i in kinds.items() if re.fullmatch(r"Xc\d+", n))
    assert clamps == {"vsw": 4, "vdd": 1}


def test_chip_keeps_the_ports_of_the_core():
    c = config.load("64")
    core = array.array(c)
    top = esd.chip(c, r_force=2.0)
    assert top.ports == core.ports
    inner = next(i for i in top.instances if i.name == "Xcore").nets
    assert dict(zip(core.ports, inner)) == {
        n: n if n in ("vsw", "vdd", "vss") else f"{n}_i" for n in core.ports}
    assert sum(i.name.startswith("Rwire_") for i in top.instances) == len(esd.FORCE)


def test_too_many_addresses_for_the_pads():
    c = config.load("1024")
    with pytest.raises(ValueError, match="address pads"):
        esd.pad_rows(replace(c, array=replace(c.array, rows=64, cols=32)))


@pytest.mark.parametrize("bad", [{"clamp_fingers": 14}, {"pitch": 80}, {"diode_strips": 2}, {"r_input": 1}])
def test_pad_limits(bad):
    with pytest.raises(config.ConfigError, match="pads"):
        config.parse({"units": [{"type": "fet", "model": "nfet_01v8", "w": 1, "l": 0.15}], "pads": bad})


def test_plain_diodes_count_the_multiplier(tmp_path, monkeypatch):
    model = tmp_path / "x" / "libs.ref/sky130_fd_pr/spice"
    model.mkdir(parents=True)
    names = ("js", "jsw", "n", "cj", "mj", "pb", "cjsw", "mjsw", "php", "vb", "ibv", "eg", "xti", "tref", "rs")
    (model / "sky130_fd_pr__diode_pd2nw_11v0.model.spice").write_text(
        ".model d d level=3\n" + "\n".join(f"+ {n} = {k + 1}" for k, n in enumerate(names)))
    lib = tmp_path / "x" / "libs.tech/ngspice/sky130.lib.spice"
    lib.parent.mkdir(parents=True)
    lib.touch()
    monkeypatch.setattr(sim, "library", lambda: lib)
    line = "Xd a c sky130_fd_pr__diode_pd2nw_11v0 perim=8.4e+07 area=8e+13 m=6"
    out = sim.plain_diodes(line).splitlines()
    assert out[-2:] == ["Rds a dx {muxts_rs_diode_pd2nw_11v0/480}", "Dd dx c muxts_diode_pd2nw_11v0 area=480 pj=504"]
    assert sim.plain_diodes("R1 a b 1") == "R1 a b 1"


def test_chip_netlist_is_consistent():
    text = spice.render(esd.chip(config.load("64")))
    defs = {m[1]: len(m[2].split()) for m in re.finditer(r"^\.subckt (\S+) (.*)$", text, re.M)}
    for ln in text.splitlines():
        if ln.startswith("X"):
            nets = [t for t in ln.split()[1:] if "=" not in t]
            ref = nets.pop()
            if not ref.startswith("sky130_fd_pr__"):
                assert len(nets) == defs[ref], ln


def test_dense_fill_keeps_its_distance():
    kdb = pytest.importorskip("klayout.db")
    from muxts.layout import fill
    from muxts.layout.geom import FILL_BLOCK, LAYERS
    ly = kdb.Layout()
    ly.dbu = 0.005
    top = ly.create_cell("t")
    top.shapes(ly.layer(*LAYERS["boundary"])).insert(kdb.DBox(0, 0, 100, 100))
    wire, device = kdb.DBox(40, 0, 45, 100), kdb.DBox(60, 20, 80, 40)
    top.shapes(ly.layer(*LAYERS["m5"])).insert(wire)
    top.shapes(ly.layer(*FILL_BLOCK[-1])).insert(device)
    got = fill._dense(ly, top, "m5", *fill.DENSE["m5"][0])
    um = lambda v: round(v / ly.dbu)
    assert got.area() * ly.dbu ** 2 > 4000
    assert (got & kdb.Region(wire.enlarged(3, 3).to_itype(ly.dbu))).is_empty()
    assert (got & kdb.Region(device.to_itype(ly.dbu))).is_empty()
    assert got.space_check(um(1.6)).count() == 0 and got.width_check(um(1.6)).count() == 0


def test_fill_counts_as_grounded_load(tmp_path):
    from muxts.layout.wires import Wires
    fet = "sky130_fd_pr__nfet_01v8 w=1 l=1"
    (tmp_path / "a").write_text("\n".join([
        ".subckt t d g s vss", f"X0 d g s vss {fet}", "C0 d a_1# 2f", "C1 a_1# g 3f", "C2 a_1# a_2# 9f", "C3 d g 1f", ".ends"]))
    Wires(tmp_path / "a").simulation_netlist(tmp_path / "b", fill=True)
    caps = {tuple(ln.split()[1:3]): float(ln.split()[3]) for ln in (tmp_path / "b").read_text().splitlines() if ln[0] == "C"}
    assert caps == {("d", "vss"): 2e-15, ("g", "vss"): 3e-15, ("d", "g"): 1e-15}


def test_fill_pieces_on_both_sides_of_a_slit_do_not_stay():
    kdb = pytest.importorskip("klayout.db")
    from muxts.layout import fill
    r = kdb.Region([kdb.Box(0, 0, 100, 100), kdb.Box(110, 0, 200, 100), kdb.Box(300, 0, 400, 100)])
    assert fill.apart(r, 50).count() == 2 and fill.apart(r, 5).count() == 3
