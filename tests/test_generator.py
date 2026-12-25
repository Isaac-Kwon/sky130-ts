"""T0: checks that need no simulator."""
import re
from dataclasses import replace
from pathlib import Path

import pytest

from muxts import array, build, characterize, config, floorplan, headroom, spice, units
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
    c = parse(array={"rows": rows, "cols": cols})
    spice.render(array.array(c))
    got = {address(i, rows) for i in range(rows * cols)}
    assert len(got) == rows * cols and max(got) < 2 ** (bits_for(rows) + bits_for(cols))


def test_unused_slots_become_spares():
    assert [s.spare for s in array.slots(parse())] == [False] + [True] * 15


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
    kinds = ["".join(sorted({x.unit.spec.type for x in s[k * 16:k * 16 + 16]})) for k in range(16)]
    assert kinds == ["fet"] * 12 + ["res"] * 2 + ["cap", "openshort"]
    assert len({x.unit.source for x in s[96:192]}) == 1 and s[96].unit.source == "sfp"
