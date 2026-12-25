"""Layout checks that need no DRC run. Building a core needs Magic and the PDK."""
from pathlib import Path

import numpy as np
import pytest

kdb = pytest.importorskip("klayout.db")
from muxts import array, config, spice
from muxts.layout import LayoutError, core, devices, logic, reduce

ROOT = Path(__file__).resolve().parent.parent
needs_magic = pytest.mark.skipif(not (devices.MAGIC.exists() and devices.RCFILE.exists()),
                                 reason="Magic or the PDK is not installed")


def conductance(path: Path, ports: list[str]) -> np.ndarray:
    """Port conductance matrix of the resistors in a netlist."""
    rs = [ln.split() for ln in path.read_text().splitlines() if ln.startswith("R")]
    nodes = ports + sorted({n for r in rs for n in r[1:3]} - set(ports))
    g = np.zeros((len(nodes),) * 2)
    for _, a, b, r in rs:
        i, j, s = nodes.index(a), nodes.index(b), 1 / float(r)
        g[i, i] += s; g[j, j] += s; g[i, j] -= s; g[j, i] -= s
    k = len(ports)
    return g[:k, :k] - g[:k, k:] @ np.linalg.solve(g[k:, k:], g[k:, :k]) if len(nodes) > k else g


def test_reduction_keeps_dc_behaviour_and_total_capacitance(tmp_path):
    rng = np.random.default_rng(1)
    names = [f"d.n{i}" for i in range(40)]
    lines = [".subckt t d.n0 b x"]
    lines += [f"X{i} d.n{i} g s{i} b sky130_fd_pr__nfet_01v8 w=1 l=1" for i in range(3)]
    k = 0
    for i in range(39):
        for j in {i + 1, int(rng.integers(i + 1, 40))}:
            lines.append(f"R{k} {names[i]} {names[j]} {rng.uniform(1, 50):.5f}")
            k += 1
    lines += [f"C{i} {n} b 1.5f" for i, n in enumerate(names)] + [".ends"]
    src, dst = tmp_path / "a.spice", tmp_path / "b.spice"
    src.write_text("\n".join(lines))
    info = reduce.reduce(src, dst, min_channels=3)
    assert info["resistors"] < info["resistors_in"]
    ports = names[:3]
    assert np.allclose(conductance(src, ports), conductance(dst, ports), rtol=1e-4)
    c = sum(float(ln.split()[3]) for ln in dst.read_text().splitlines() if ln.startswith("C"))
    assert c == pytest.approx(40 * 1.5e-15)


def test_track_order_cycle_is_reported():
    spans = {"a": (0, 1), "b": (0, 1)}
    assert logic._tracks(spans, {"b": {"a"}}, 4) == {"a": 0, "b": 1}
    with pytest.raises(LayoutError, match="cycle"):
        logic._tracks(spans, {"a": {"b"}, "b": {"a"}}, 4)
    with pytest.raises(LayoutError, match="too few tracks"):
        logic._tracks(spans, {}, 1)


def test_drawn_netlist_has_no_ideal_resistors():
    text = spice.render(array.array(config.load(ROOT / "configs" / "default.yaml"), drawn=True))
    rs = [ln for ln in text.splitlines() if ln.startswith("R")]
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
