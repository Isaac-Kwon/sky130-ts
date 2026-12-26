"""Configuration: strict parsing and every check that needs no simulation."""
from __future__ import annotations

import itertools
from dataclasses import MISSING, dataclass, field, fields
from pathlib import Path

import yaml

from . import primitives as prim


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class SwitchSlice:
    """One transmission-gate slice. Switch strength is set by paralleling slices."""
    wn: float = 5.0
    wp: float = 10.0
    l: float = 0.5
    nmos: str = "nfet_g5v0d10v5"
    pmos: str = "pfet_g5v0d10v5"

    @property
    def key(self) -> str:
        return f"{self.nmos}:{self.wn:g}/{self.pmos}:{self.wp:g}/L{self.l:g}"


@dataclass(frozen=True)
class Supplies:
    vsw: float = 5.0        # switch and decoder supply
    vsw_tol: float = 0.1    # +/- fraction covered by characterization
    vdd: float = 1.8        # address input domain and DUT full scale
    vsp: float = 2.8        # PMOS source and n-well bias


@dataclass(frozen=True)
class SwitchSizes:
    force: int = 16         # slices in the drain force switch of a slot
    column: int = 32        # slices in the drain force switch of a column
    sense: int = 1
    gate: int = 1


@dataclass(frozen=True)
class ArrayShape:
    rows: int = 4
    cols: int = 4
    r_trunk: float = 0.3    # ohm per column pitch on the horizontal force trunks
    r_col: float = 0.6      # ohm per row pitch on the vertical force buses
    open_per_column: bool = True  # every column has an open slot, the baseline for that
                                  # column's own leakage and capacitance
    spread: bool = False    # place units so that the array can check itself (arrange.py);
                            # otherwise they follow the order of the list
    pairs: int = 0          # with spread: so many pairs of every device sit side by side,
                            # to measure random mismatch


@dataclass(frozen=True)
class Headroom:
    max_drop: float = 0.5   # V allowed across the force switch
    pad_margin: float = 0.1 # V kept between a force pad and the switch rails
    max_source_lift: float = 0.1  # V the source may move along the source bus


@dataclass(frozen=True)
class Pads:
    """Probe pads with ESD protection, two rows below the core (muxts/esd.py). The block is
    the same for every array size, so one probe card fits all."""
    enabled: bool = False
    opening: float = 60.0   # um, side of the glass opening
    pitch: float = 100.0    # um
    diode_strips: int = 6   # strips of 2 x 40 um in each diode between a pad and a supply
    clamp_fingers: int = 20 # 50 um gate fingers of one supply clamp
    r_input: float = 10.0   # um, length of the 5.73 um wide poly resistor behind sense and input pads


@dataclass(frozen=True)
class UnitSpec:
    type: str
    model: str = ""
    w: float = 0.0
    l: float = 0.0
    nf: int = 1
    m: int = 1
    name: str = ""
    waiver: str = ""        # reason for accepting a LIMITED headroom verdict
    dnw: bool = False       # NMOS in deep n-well with body tied to its source
    guard_ring: bool = True # layout intent only, no effect on the netlist

    @property
    def key(self) -> str:
        """Identifies the DUT electrically (used for characterization data)."""
        return (f"{self.type}:{self.model}:w{self.w:g}:l{self.l:g}"
                f":nf{self.nf}:m{self.m}{':dnw' if self.dnw else ''}")


QUIET_L = 0.5   # um. FETs at least this long leak less than 0.2 nA at 125 C when off
UNIT_TYPES = ("fet", "res", "cap", "open", "short")


@dataclass(frozen=True)
class Config:
    name: str = "muxts"
    supplies: Supplies = field(default_factory=Supplies)
    slice: SwitchSlice = field(default_factory=SwitchSlice)
    switch: SwitchSizes = field(default_factory=SwitchSizes)
    array: ArrayShape = field(default_factory=ArrayShape)
    headroom: Headroom = field(default_factory=Headroom)
    pads: Pads = field(default_factory=Pads)
    units: tuple[UnitSpec, ...] = ()
    monitors: tuple[UnitSpec, ...] = ()   # standard FETs that take the open slot's place in
                                          # columns of FETs, in turn; switched off they are the baseline

    @property
    def slots(self) -> int:
        return self.array.rows * self.array.cols

    @property
    def free_slots(self) -> int:
        """Slots left for the units list."""
        return self.slots - (self.array.cols if self.array.open_per_column else 0)

    @property
    def r_bus_max(self) -> float:
        """Force bus resistance from the pad to the farthest slot."""
        return self.array.r_trunk * self.array.cols + self.array.r_col * self.array.rows


def _build(cls, data, where: str):
    """Make a flat dataclass from a mapping, rejecting unknown keys and wrong types."""
    if not isinstance(data, dict):
        raise ConfigError(f"{where}: expected a mapping, got {data!r}")
    known = {f.name: f for f in fields(cls)}
    extra = set(data) - set(known)
    if extra:
        raise ConfigError(f"{where}: unknown keys {sorted(extra)}; known: {sorted(known)}")
    out = {}
    for k, v in data.items():
        want = known[k].type
        if want == "float" and isinstance(v, int) and not isinstance(v, bool):
            v = float(v)
        if type(v).__name__ != want:
            raise ConfigError(f"{where}.{k}: expected {want}, got {v!r}")
        out[k] = v
    missing = [n for n, f in known.items() if n not in out
               and f.default is MISSING and f.default_factory is MISSING]
    if missing:
        raise ConfigError(f"{where}: missing {missing}")
    return cls(**out)


def _expand(entry: dict, where: str) -> list[dict]:
    """`sweep: {w: [..], l: [..]}` becomes one unit per combination, and
    `repeat: n` places the whole group n times."""
    if not isinstance(entry, dict):
        raise ConfigError(f"{where}: expected a mapping, got {entry!r}")
    entry = dict(entry)
    sweep = entry.pop("sweep", None)
    repeat = entry.pop("repeat", 1)
    if type(repeat) is not int or repeat < 1:
        raise ConfigError(f"{where}.repeat: expected a positive whole number, got {repeat!r}")
    if sweep is None:
        return [entry] * repeat
    if not isinstance(sweep, dict) or not all(isinstance(v, list) and v for v in sweep.values()):
        raise ConfigError(f"{where}.sweep: expected a mapping of non-empty lists")
    clash = set(sweep) & set(entry)
    if clash:
        raise ConfigError(f"{where}: {sorted(clash)} given both directly and in sweep")
    return [{**entry, **dict(zip(sweep, combo))}
            for combo in itertools.product(*sweep.values())] * repeat


def parse(data: dict) -> Config:
    if not isinstance(data, dict):
        raise ConfigError("top level: expected a mapping")
    data = dict(data)
    sections = {"supplies": Supplies, "slice": SwitchSlice, "switch": SwitchSizes,
                "array": ArrayShape, "headroom": Headroom, "pads": Pads}
    kw = {k: _build(cls, data.pop(k), k) for k, cls in sections.items() if k in data}
    for part in ("units", "monitors"):
        raw = data.pop(part, [])
        if not isinstance(raw, list):
            raise ConfigError(f"{part}: expected a list")
        kw[part] = tuple(_build(UnitSpec, e, f"{part}[{i}]")
                         for i, entry in enumerate(raw) for e in _expand(entry, f"{part}[{i}]"))
    if "name" in data:
        kw["name"] = data.pop("name")
    if data:
        raise ConfigError(f"top level: unknown keys {sorted(data)}")
    cfg = Config(**kw)
    validate(cfg)
    return cfg


def load(path: str | Path) -> Config:
    """A file, or just the number of slots for one of the ready-made arrays (configs/array256.yaml)."""
    if str(path).isdigit():
        ready = Path(__file__).resolve().parent.parent / "configs"
        sizes = sorted(int(p.stem[5:]) for p in ready.glob("array*.yaml"))
        if int(str(path)) not in sizes:
            raise ConfigError(f"no ready-made array of {path} slots; there are {', '.join(map(str, sizes))}")
        path = ready / f"array{path}.yaml"
    return parse(yaml.safe_load(Path(path).read_text()))


def validate(cfg: Config) -> None:
    s, sl = cfg.supplies, cfg.slice
    if not (isinstance(cfg.name, str) and cfg.name.replace("_", "a").isalnum()):
        raise ConfigError(f"name: {cfg.name!r} must be letters, digits and _")
    if cfg.array.rows < 1 or cfg.array.cols < 1 or min(cfg.array.r_trunk, cfg.array.r_col) <= 0:
        raise ConfigError("array: rows and cols must be at least 1, r_trunk and r_col positive")
    if min(cfg.switch.force, cfg.switch.column, cfg.switch.sense, cfg.switch.gate) < 1:
        raise ConfigError("switch: every switch needs at least 1 slice")
    if not cfg.units:
        raise ConfigError("units: the list is empty")
    if len(cfg.units) > cfg.free_slots:
        raise ConfigError(f"units: {len(cfg.units)} units do not fit in the {cfg.free_slots} free "
                          f"slots of {cfg.slots}")
    try:
        n = prim.check_fet(sl.nmos, sl.wn, sl.l)
        p = prim.check_fet(sl.pmos, sl.wp, sl.l)
    except prim.DeviceError as e:
        raise ConfigError(f"slice: {e}") from None
    if (n.polarity, p.polarity) != ("n", "p"):
        raise ConfigError("slice: nmos and pmos polarities are wrong")
    vhi = s.vsw * (1 + s.vsw_tol)
    if vhi > min(n.vmax, p.vmax) + 1e-9:
        raise ConfigError(f"supplies: vsw reaches {vhi:.2f} V, above the "
                          f"{min(n.vmax, p.vmax)} V limit of the switch devices")
    vlo = s.vsw * (1 - s.vsw_tol)
    if not s.vdd <= s.vsp <= vlo:
        raise ConfigError(f"supplies: vsp must be between vdd ({s.vdd} V) and the "
                          f"lowest vsw ({vlo:.2f} V)")
    pads = cfg.pads
    if pads.pitch < 100 or not 40 <= pads.opening <= pads.pitch - 40:
        raise ConfigError("pads: pitch must be at least 100 um, opening between 40 um and pitch - 40 um")
    if not 4 <= pads.diode_strips <= 8 or not 12 <= pads.clamp_fingers <= 20 or pads.clamp_fingers % 4 or not 5 <= pads.r_input <= 30:
        raise ConfigError("pads: diode_strips 4 to 8, clamp_fingers 12, 16 or 20, r_input 5 to 30 um")
    for u in cfg.monitors:
        if u.type != "fet" or u.l < QUIET_L:
            raise ConfigError(f"monitors: {u.type} {u.model} must be a FET with l of at least {QUIET_L}, "
                              "so that it is quiet when switched off")
    if cfg.array.pairs < 0 or cfg.array.pairs and not cfg.array.spread:
        raise ConfigError("array.pairs: must be 0 or more, and needs array.spread")
    if cfg.monitors and not (cfg.array.spread and cfg.array.open_per_column):
        raise ConfigError("monitors: need array.spread and array.open_per_column")
    for where, u in [(f"{part}[{i}] ({u.type} {u.model})", u) for part in ("units", "monitors")
                     for i, u in enumerate(getattr(cfg, part))]:
        if u.type not in UNIT_TYPES:
            raise ConfigError(f"{where}: type must be one of {UNIT_TYPES}")
        try:
            if u.type == "fet":
                vmax = prim.check_fet(u.model, u.w, u.l, u.nf, u.m).vmax
            elif u.type == "res":
                vmax = prim.check_res(u.model, u.l, u.m).vmax
            elif u.type == "cap":
                vmax = prim.check_cap(u.model, u.w, u.l, u.m).vmax
            else:
                vmax = s.vdd
        except prim.DeviceError as e:
            raise ConfigError(f"{where}: {e}") from None
        if s.vdd > vmax:
            raise ConfigError(f"{where}: vdd {s.vdd} V is above the device limit {vmax} V")
        if u.dnw and not (u.type == "fet" and prim.FETS[u.model].polarity == "n"):
            raise ConfigError(f"{where}: dnw applies to NMOS only")
