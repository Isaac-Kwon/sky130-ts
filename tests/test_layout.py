"""Layout checks that need no DRC run. Building a core needs Magic and the PDK."""
from pathlib import Path

import numpy as np
import pytest

kdb = pytest.importorskip("klayout.db")
from muxts import array, config, spice
from muxts.layout import LayoutError, core, devices, logic
from muxts.layout.wires import Net, Wires

ROOT = Path(__file__).resolve().parent.parent
needs_magic = pytest.mark.skipif(not (devices.MAGIC.exists() and devices.RCFILE.exists()),
                                 reason="Magic or the PDK is not installed")


def test_net_solver_against_hand_calculation():
    """a and b reach p through 1 and 3 ohm. Equal currents: mean drop (0.5 + 1.5) / 2."""
    n = Net([("p", "a", 1.0), ("p", "m", 1.0), ("m", "b", 2.0), ("m", "x", 5.0)], {"p", "a", "b"})
    assert n.drop(["a", "b"], ["p"], ["a", "b"], ["p"]) == pytest.approx(1.0)
    assert n.drop(["a"], ["b"], ["a"], ["p"]) == pytest.approx(1.0)      # p only senses


def test_net_elimination_is_exact():
    rng = np.random.default_rng(1)
    links = [(f"n{i}", f"n{j}", float(rng.uniform(1, 50)))
             for i in range(39) for j in {i + 1, int(rng.integers(i + 1, 40))}]
    keep = {"n0", "n7", "n39"}
    few, every = Net(links, keep), Net(links, {f"n{i}" for i in range(40)})
    assert len(few.index) < 40 == len(every.index)
    args = ["n0"], ["n39"], ["n7"], ["n39"]
    assert few.drop(*args) == pytest.approx(every.drop(*args), rel=1e-6)


def test_simulation_netlist_keeps_devices_and_capacitance(tmp_path):
    fet = "sky130_fd_pr__nfet_01v8 w=1 l=1"
    (tmp_path / "a").write_text("\n".join([
        ".subckt t p g q b", f"X0 p.t0 g q b {fet}", f"X1 p.t1 g q b {fet}", "R0 p p.t0 1",
        "R1 p.n1 p.t1 3", "C0 p.n1 b 1.5f", "C1 b p.t0 0.5f", "C2 p p.n1 9f", ".ends"]))
    Wires(tmp_path / "a").simulation_netlist(tmp_path / "b")
    assert (tmp_path / "b").read_text().splitlines() == [
        ".subckt t p g q b", f"X0 p g q b {fet} m=2", "C0 b p 2e-15", ".ends"]


def test_plate_capacitance_of_mim_is_not_counted_twice(tmp_path):
    cap = "sky130_fd_pr__cap_mim_m3_1 l=20 w=10"
    (tmp_path / "a").write_text("\n".join([
        ".subckt t d s", f"X0 a_1# s {cap}", "X1 a_1# d sky130_fd_pr__res_generic_m3 w=1 l=1",
        "C0 s a_1# 20f", ".ends"]))
    Wires(tmp_path / "a").simulation_netlist(tmp_path / "b")
    lines = (tmp_path / "b").read_text().splitlines()
    assert float(lines[3].split()[3]) == pytest.approx(20e-15 - 84.03e-18 * 200)
    assert lines[1:3] == [f"X0 a_1 s {cap}", "Rm1 a_1 d 1e-3"]


def test_contact_resistance_is_placed_between_taps_and_device():
    c = config.load(ROOT / "configs" / "default.yaml")
    text = spice.render(array.array(c, contacts={6: (2.0, 3.0)}))
    unit = text[text.index(".subckt unit_pfet_01v8_w7_l0p15_s6"):].split(".ends")[0]
    assert "Rkd d d_dut 2" in unit and "Rks s_dut sfp 3" in unit
    assert "Xdut d_dut gi s_dut s_dut" in unit


def test_track_order_cycle_is_reported():
    spans = {"a": (0, 1), "b": (0, 1)}
    assert logic._tracks(spans, {"b": {"a"}}, 4) == {"a": 0, "b": 1}
    with pytest.raises(LayoutError, match="cycle"):
        logic._tracks(spans, {"a": {"b"}, "b": {"a"}}, 4)
    with pytest.raises(LayoutError, match="too few tracks"):
        logic._tracks(spans, {}, 1)


def test_drawn_netlist_has_no_ideal_resistors():
    c = config.parse({"units": [{"type": "short"}]})
    rs = [ln for ln in spice.render(array.array(c, drawn=True)).splitlines() if ln.startswith("R")]
    assert len(rs) == 1 and "res_generic_m3" in rs[0]


@needs_magic
def test_core_follows_the_configuration(tmp_path):
    c = config.parse({"name": "tiny", "array": {"rows": 2, "cols": 3}, "units": [
        {"type": "fet", "model": "nfet_01v8", "w": 1, "l": 0.15},
        {"type": "res", "model": "res_high_po_0p35", "l": 10}, {"type": "open"}]})
    built = core.build(c, tmp_path)
    slots = [i for i in built.cell.each_inst() if i.cell.name.startswith("slot_")]
    assert len(slots) == 6 and len(built.pitches) == 3
    assert built.width < 200 and built.height < 250


@needs_magic
@pytest.mark.parametrize("unit, text", [
    ({"type": "fet", "model": "nfet_01v8", "w": 4, "l": 0.15, "dnw": True}, "dnw"),
    ({"type": "fet", "model": "nfet_01v8", "w": 4, "l": 0.15, "nf": 2}, "nf = 1"),
    ({"type": "cap", "model": "cap_mim_m3_2", "w": 10, "l": 10}, "cap_mim_m3_1"),
    ({"type": "cap", "model": "cap_mim_m3_1", "w": 10, "l": 30}, "too tall")])
def test_undrawable_units_are_errors(tmp_path, unit, text):
    c = config.parse({"units": [unit, {"type": "open"}]})
    with pytest.raises(LayoutError, match=text):
        core.build(c, tmp_path)


def _gds(path, *rects):
    import klayout.db as kdb
    ly = kdb.Layout()
    top = ly.create_cell("t")
    for layer, *box in rects:
        top.shapes(ly.layer(*layer)).insert(kdb.DBox(*box))
    ly.write(str(path))
    return path


def test_latchup_check_measures_the_distance_to_the_tap(tmp_path):
    from muxts.layout import latchup

    def nmos_and_tap(gap):
        return _gds(tmp_path / f"{gap}.gds", ((65, 20), 0, 0, 1, 1), ((93, 44), -.2, -.2, 1.2, 1.2),
                    ((65, 44), 1 + gap, 0, 2 + gap, 1), ((94, 20), .8 + gap, -.2, 2.2 + gap, 1.2),
                    ((66, 44), 1.4 + gap, .4, 1.57 + gap, .57))
    assert latchup.untapped(nmos_and_tap(10)) == 0
    assert latchup.untapped(nmos_and_tap(10), latchup.NEAR) == 1
    assert latchup.untapped(nmos_and_tap(20)) == 1


def test_density_check_finds_a_solid_plate(tmp_path):
    from muxts.layout import latchup
    gds = _gds(tmp_path / "d.gds", ((68, 20), 0, 0, 60, 60), ((69, 20), 0, 0, 200, 10))
    res = latchup.dense_windows(gds)
    assert res["m1"] == {"highest": 1.0, "above": 1}
    assert res["m2"] == {"highest": 0.2, "above": 0}
