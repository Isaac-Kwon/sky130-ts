"""T0: checks that need no simulator."""
import json
import re
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from muxts import array, build, characterize, config, floorplan, headroom, health, spice, units
from muxts.decoder import address, bits_for, decoder

ROOT = Path(__file__).resolve().parent.parent
CONFIGS = sorted((ROOT / "configs").glob("*.yaml"))
DATA = ROOT / "data" / "characterization.json"
NFET = {"type": "fet", "model": "nfet_01v8", "w": 1, "l": 0.15}


def parse(**kw):
    return config.parse({"units": [NFET], **kw})


@pytest.fixture(params=CONFIGS, ids=lambda p: p.stem)
def cfg(request):
    return config.load(request.param)


def test_netlist_is_consistent(cfg):
    """Every subcircuit call matches a definition with the same number of nets."""
    text = spice.render(array.array(cfg))
    defs = {m[1]: len(m[2].split()) for m in re.finditer(r"^\.subckt (\S+) (.*)$", text, re.M)}
    assert len(defs) == text.count(".subckt")
    calls = [ln.split() for ln in text.splitlines() if ln.startswith("X")]
    for c in calls:
        nets = [t for t in c[1:] if "=" not in t]
        ref = nets.pop()
        if not ref.startswith("sky130_fd_pr__"):
            assert len(nets) == defs[ref], c


def test_no_floating_nets(cfg):
    """Inside each subcircuit, a net that is not a port has at least two connections."""
    def walk(s):
        yield s
        for c in s.children():
            yield from walk(c)
    for s in {x.name: x for x in walk(array.array(cfg))}.values():
        count = {}
        for i in s.instances:
            for n in i.nets:
                count[n] = count.get(n, 0) + 1
        lonely = [n for n, k in count.items() if k < 2 and n not in s.ports]
        assert not lonely, (s.name, lonely)


def test_every_unit_kind_has_the_common_ports(cfg):
    for s in array.slots(cfg):
        assert s.unit.subckt(cfg).ports == units.PORTS


def test_addresses_are_unique_and_fit(cfg):
    got = [s.address for s in array.slots(cfg)]
    assert len(set(got)) == cfg.slots and max(got) < 2 ** array.address_bits(cfg)


@pytest.mark.parametrize("rows,cols", [(1, 1), (1, 5), (3, 5), (4, 4), (16, 16)])
def test_decoder_logic_is_exhaustively_one_hot(rows, cols):
    """Evaluate the generated gates for every address, with EN high and low."""
    n = bits_for(rows) + bits_for(cols)
    dec = decoder(rows, cols)
    order = []  # gates sorted so that inputs are known
    known = {f"a{i}" for i in range(n)} | {"en", "vsw", "vss"}
    left = list(dec.instances)
    while left:
        ready = [i for i in left if set(i.nets[:i.ref.ports.index("y")]) <= known]
        assert ready, "combinational loop"
        order += ready
        known |= {i.nets[i.ref.ports.index("y")] for i in ready}
        left = [i for i in left if i not in ready]
    valid = {address(i, rows): i for i in range(rows * cols)}
    for code in range(2 ** n):
        for en in (0, 1):
            v = {f"a{i}": code >> i & 1 for i in range(n)} | {"en": en}
            for g in order:
                k = g.ref.ports.index("y")
                v[g.nets[k]] = int(not all(v[x] for x in g.nets[:k]))
            on = [c * rows + r for c in range(cols) for r in range(rows)
                  if v[f"row{r}"] and v[f"col{c}"]]
            assert on == ([valid[code]] if en and code in valid else [])


@pytest.mark.parametrize("rows,cols", [(1, 1), (1, 5), (3, 5), (6, 1), (32, 16)])
def test_odd_shapes(rows, cols):
    c = parse(array={"rows": rows, "cols": cols, "open_per_column": rows > 1})
    spice.render(array.array(c))
    got = {address(i, rows) for i in range(rows * cols)}
    assert len(got) == rows * cols and max(got) < 2 ** (bits_for(rows) + bits_for(cols))


def test_unused_slots_become_spares():
    s = array.slots(parse())
    assert [x.index for x in s if x.unit.spec.type != "open"] == [1]
    assert [x.index for x in s if not x.spare] == [0, 1, 4, 8, 12]


def test_sweep_expands_to_all_combinations():
    c = config.parse({"units": [{"type": "fet", "model": "nfet_01v8",
                                 "sweep": {"w": [1, 2], "l": [0.15, 0.5, 1]}}]})
    assert [(u.w, u.l) for u in c.units] == [(w, l) for w in (1, 2) for l in (0.15, 0.5, 1)]


@pytest.mark.parametrize("change,message", [
    ({"units": []}, "empty"),
    ({"units": [NFET] * 17}, "do not fit"),
    ({"units": [{**NFET, "widht": 1}]}, "unknown keys"),
    ({"units": [{**NFET, "w": "wide"}]}, "expected float"),
    ({"units": [{**NFET, "model": "nfet_99"}]}, "unknown FET"),
    ({"units": [{**NFET, "l": 0.1}]}, "length"),
    ({"units": [{**NFET, "nf": 4}]}, "finger width"),
    ({"units": [{**NFET, "type": "diode"}]}, "type must be"),
    ({"units": [{**NFET, "model": "pfet_01v8", "dnw": True}]}, "NMOS only"),
    ({"units": [{**NFET, "w": 1, "sweep": {"w": [1]}}]}, "both"),
    ({"units": [{"type": "cap", "model": "cap_mim_m3_1", "w": 50, "l": 20}]}, "width"),
    ({"supplies": {"vsw": 5.5}}, "above"),
    ({"supplies": {"vsp": 4.8}}, "vsp"),
    ({"supplies": {"vdd": 2.5}}, "device limit"),
    ({"slice": {"nmos": "nfet_01v8", "pmos": "pfet_01v8"}}, "limit of the switch"),
    ({"switch": {"force": 0}}, "at least 1"),
    ({"units": [{**NFET, "repeat": 0}]}, "repeat"),
    ({"monitors": [NFET], "array": {"spread": True}}, "quiet"),
    ({"monitors": [{**NFET, "l": 1}]}, "need array.spread"),
    ({"arrray": {}}, "unknown keys"),
])
def test_bad_configurations_are_rejected(change, message):
    with pytest.raises(config.ConfigError, match=message):
        parse(**change)


def test_same_name_with_different_body_is_an_error():
    top = spice.Subckt("top", ("a",))
    for k in (1.0, 2.0):
        s = spice.Subckt("cell", ("a",))
        s.resistor("r", "a", "a", k)
        top.add(f"i{k:g}", s, {"a": "a"})
    with pytest.raises(ValueError, match="both named"):
        spice.render(top)


def test_new_unit_kind_needs_no_other_change(monkeypatch):
    class Series(units.ResUnit):
        def dut(self, s):
            s.resistor("x", "d", "sfn", 50)
    monkeypatch.setitem(units.UNITS, "res", Series)
    c = config.parse({"units": [{"type": "res", "model": "res_high_po_0p35", "l": 5}]})
    assert "Rx d sfn 50" in spice.render(array.array(c))


# ------------------------------------------------------------------ headroom
def test_shipped_configs_build(cfg, tmp_path):
    out = build.build(cfg, characterize.load(DATA), tmp_path)
    text = (out / f"{cfg.name}.spice").read_text()
    assert "* HEADROOM" in text and "* LIMITATIONS" in text
    assert all(x in text for x in build.ALWAYS)


def test_weak_switch_blocks_the_build_until_waived(tmp_path):
    data = characterize.load(DATA)
    c = config.load(ROOT / "configs" / "default.yaml")
    weak = replace(c, switch=replace(c.switch, force=1, column=4))
    with pytest.raises(build.HeadroomError, match="nfet_01v8_w7_l0p15"):
        build.build(weak, data, tmp_path)
    assert not list(tmp_path.iterdir())
    waived = replace(weak, units=tuple(replace(u, waiver="low current only") for u in c.units))
    out = build.build(waived, data, tmp_path)
    for f in ("limits.md", f"{c.name}.spice"):
        assert "LIMITED" in (out / f).read_text() and "low current only" in (out / f).read_text()


def test_resistor_current_density_is_limited():
    data = characterize.load(DATA)
    c = config.load(ROOT / "configs" / "default.yaml")
    r = c.units[8]
    key = characterize.dut_key(r, 1.8)
    hot = {**data, "dut_imax": {**data["dut_imax"], key: 0.36 * 500e-6}}
    v = headroom.assess(r, c, hot)
    assert v.status == "LIMITED" and v.ilimit == pytest.approx(0.35 * 500e-6)


def test_source_bus_lift_is_limited():
    data = characterize.load(DATA)
    c = config.load(ROOT / "configs" / "default.yaml")
    v = headroom.assess(c.units[0], c, data)
    assert v.status == "PASS" and v.lift == pytest.approx(v.imax * c.r_bus_max)
    tight = replace(c, headroom=replace(c.headroom, max_source_lift=v.lift / 2))
    w = headroom.assess(c.units[0], tight, data)
    assert w.status == "LIMITED" and w.ilimit == pytest.approx(v.imax / 2)


def test_limit_current_is_consistent():
    data = characterize.load(DATA)
    c = config.load(ROOT / "configs" / "default.yaml")
    weak = replace(c, switch=replace(c.switch, force=2, column=8))
    v = headroom.assess(c.units[0], weak, data)
    assert v.status == "LIMITED" and 0 < v.ilimit < v.imax
    at_limit = {**data, "dut_imax": {**data["dut_imax"],
                characterize.dut_key(c.units[0], 1.8): v.ilimit * 0.999}}
    assert headroom.assess(c.units[0], weak, at_limit).status == "PASS"


def test_missing_characterization_is_an_error(tmp_path):
    with pytest.raises(headroom.MissingData, match="characterize"):
        build.build(parse(), {"switch": {}, "dut_imax": {}}, tmp_path)


# ----------------------------------------------------------------- floorplan
def test_floorplan_blocks_do_not_overlap(cfg):
    p = floorplan.plan(cfg)
    solid = [r for r in p.rects if r.kind in ("switch", "logic", "dut")]
    for i, a in enumerate(solid):
        for b in solid[i + 1:]:
            apart = (a.x + a.w <= b.x + 1e-6 or b.x + b.w <= a.x + 1e-6
                     or a.y + a.h <= b.y + 1e-6 or b.y + b.h <= a.y + 1e-6)
            assert apart, (a, b)


def test_floorplan_buses_clear_the_duts_and_the_modelled_resistance(cfg):
    p = floorplan.plan(cfg)
    assert p.r_path < p.r_modelled
    for d in (r for r in p.rects if r.kind == "dut"):
        assert all(b.x + b.w <= d.x or b.x >= d.x + d.w for b in p.rects if b.kind == "bus")


def test_array256_layout_of_families():
    c = config.load(ROOT / "configs" / "array256.yaml")
    s = array.slots(c)
    count = {t: sum(x.unit.spec.type == t for x in s) for t in ("fet", "res", "cap", "short", "open")}
    assert count == {"fet": 205, "res": 32, "cap": 12, "short": 4, "open": 3} and not any(x.spare for x in s)


def test_spread_puts_equal_devices_in_different_rows_and_columns():
    c = config.load(ROOT / "configs" / "array256.yaml")
    where = {}
    for x in array.slots(c):
        where.setdefault((x.unit.spec.type, x.label), []).append(divmod(x.index, 16))
    for (kind, label), at in where.items():
        assert len({r for _, r in at}) == len(at), label
        least = 3 if kind == "res" else len(at)       # long resistors share three columns
        assert len({k for k, _ in at}) >= least, label
    assert len(where["fet", "nfet_01v8_w2_l0p5"]) == 4 + 7 and len(where["fet", "pfet_01v8_w2_l0p5"]) == 4 + 6


def test_spread_keeps_every_unit_for_other_shapes():
    for rows, cols, n in ((4, 5, 9), (8, 3, 21), (5, 5, 1)):
        c = parse(array={"rows": rows, "cols": cols, "spread": True},
                  units=[{"type": "fet", "model": "nfet_01v8", "w": 1 + k % 7, "l": 0.15} for k in range(n)])
        s = array.slots(c)
        assert sorted(x.unit.spec.w for x in s if x.unit.has_gate) == sorted(u.w for u in c.units)
        assert all(array.column_open(c, x).index // rows == x.index // rows for x in s)


def _health(monitors=True, **change):
    c = config.load(ROOT / "configs" / "array256.yaml")
    ref = json.loads((ROOT / "data" / "health.json").read_text())
    return health.plan(replace(c, array=replace(c.array, **change), monitors=c.monitors if monitors else ()), ref)


def test_every_single_fault_shows_and_has_its_own_pattern():
    p = _health()
    assert not p.missed and not p.twins and len(p.locate) < 60
    assert all(len(v & set(p.quick)) >= 2 for v in p.shows.values())
    for f in p.shows:
        got = {q: p.model.current(q, f) for q in p.locate}
        assert [g for g, _ in health.diagnose(p, got)[1]] == [f]
    assert health.diagnose(p, {q: p.expected[q] * 1.4 for q in p.locate}) == ([], [])


def test_open_slots_in_one_row_would_hide_its_faults():
    assert {f.name for f in _health(monitors=False, spread=False).missed} >= {"row 0 never selected"}


def test_one_bad_slot_is_not_taken_for_a_line_fault():
    p = _health()
    q = next(q for q in p.locate if p.expected[q] > 1e-5)
    wrong, guess = health.diagnose(p, {x: 0.0 if x == q else i for x, i in p.expected.items()})
    assert wrong == [q] and not guess


SIZES = (64, 128, 256, 512, 1024)


@pytest.mark.parametrize("size", SIZES)
def test_every_size_has_quiet_baselines_and_finds_every_fault(size):
    c = config.load(str(size))
    assert c.slots == size and len(c.units) == c.free_slots
    for x in array.slots(c):
        o = array.column_open(c, x)
        assert o.index // c.array.rows == x.index // c.array.rows
        if o.unit.spec.type != "open":      # another long FET on the same source bus
            assert o.unit.spec.l >= 0.5 and o.index != x.index and o.unit.source == x.unit.source
        assert x.unit.spec.type != "cap" or o.unit.spec.type == "open"
    p = health.plan(c, json.loads((ROOT / "data" / "health.json").read_text()))
    assert not p.missed and not p.twins


@pytest.mark.parametrize("size", (512, 1024))
def test_pairs_sit_side_by_side_and_differ_in_two_address_bits(size):
    c = config.load(str(size))
    count = {}
    for a, b in array.pairs(c):
        assert b.index == a.index + 1 and a.unit.spec == b.unit.spec
        assert (a.address ^ b.address).bit_count() >= 2
        count[a.label] = count.get(a.label, 0) + 1
    kinds = {x.label for x in array.slots(c) if x.unit.spec.type in ("fet", "res", "cap")}
    assert set(count) == kinds and min(count.values()) >= c.array.pairs


def test_bad_sizes_and_too_many_pairs_are_refused():
    with pytest.raises(config.ConfigError, match="64, 128, 256, 512, 1024"):
        config.load("300")
    c = config.load("512")
    with pytest.raises(config.ConfigError, match="do not fit"):
        array.slots(replace(c, array=replace(c.array, pairs=4)))


def test_open_per_column_can_be_switched_off():
    d = parse(array={"rows": 4, "cols": 4, "open_per_column": False})
    assert d.free_slots == 16 and array.slots(d)[0].unit.spec.type == "fet"
    with pytest.raises(config.ConfigError, match="free"):
        parse(array={"rows": 1, "cols": 4})


def test_points_with_a_sense_pad_outside_the_supplies_are_dropped():
    sys.path.insert(0, str(ROOT / "sim"))
    import bench
    d = np.array([[0, 1e-6, 1e-6, 1, 1.0, 2.8], [1, 7e-3, 0.17, 1, 5.7, -0.9], [2, 2e-6, 2e-6, 1, 1.0, 2.8]])
    kept, n = bench.possible(d, 4.5)
    assert n == 1 and list(kept[:, 0]) == [0, 2]


def test_unsettled_leakage_points_are_dropped():
    sys.path.insert(0, str(ROOT / "sim"))
    import bench
    v = np.arange(6) * 0.05
    i = np.array([1.5e-8, 1.3e-8, 1.1e-8, -7.8e-5, 0.9e-8, 0.8e-8])
    kept, n = bench.settled(np.c_[v, i])
    assert n == 1 and list(kept[:, 0]) == [v[k] for k in (0, 1, 2, 4, 5)]
    assert bench.settled(np.c_[v, np.abs(i[[0, 1, 2, 2, 4, 5]])])[1] == 0
    i[2] = -7.7e-5                      # two false points in a row
    assert bench.settled(np.c_[v, i])[1] == 2
