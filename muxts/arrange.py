"""Which unit goes into which slot, when `array.spread` is on.

The array can then check itself with DC readings alone:
- Each column has one open slot or monitor (a standard FET, in columns of FETs), and no row has two while there are enough rows. So every row
  line and every column line also selects real devices, and a dead line shows.
- Equal devices sit in different rows and columns. A fault in a line shifts one of them
  against the others.
- Slots whose addresses differ in one bit hold devices with clearly different currents.
  A stuck address line then changes the readings.
Long devices share as few columns as possible, because the longest one sets the width of its
column.

array.pairs also puts copies of each device side by side in a column, to measure the random
difference between equal devices without the trends across the chip. Such a pair sits in rows
1 and 2, or 3 and 4, and so on. The addresses then differ in two bits or more, so a stuck
address line does not swap one for the other. The result depends on the configuration only."""
from __future__ import annotations

import random
from functools import lru_cache

from .config import QUIET_L, Config, ConfigError, UnitSpec
from .decoder import address, bits_for
from .primitives import FETS

LONG = 4.0        # um, devices longer than this go into the wide columns
ALIKE = 2.0       # currents within this factor count as hard to tell apart
SAME_LINE, SAME_READING, OFF_CENTRE = 20.0, 1.0, 0.05


def _length(u: UnitSpec) -> float:
    return {"res": u.l, "cap": u.w * u.m, "fet": u.l}.get(u.type, 0.0)


def _current(u: UnitSpec) -> float:
    """Rough current in uA at full bias, only used to keep similar readings apart."""
    if u.type == "fet":
        return (300 if FETS[u.model].polarity == "n" else 100) * u.w * u.m * u.nf / u.l ** 0.7
    if u.type == "res":
        return (2000 if "xhigh" not in u.model else 300) * u.m / u.l
    return 1e5 if u.type == "short" else 0.0


def _bus(u: UnitSpec) -> str:
    return "sfp" if u.type == "fet" and FETS[u.model].polarity == "p" else "sfn"


def _alike(a: UnitSpec, b: UnitSpec) -> bool:
    x, y = sorted((_current(a), _current(b)))
    return y == 0 or (x > 0 and y / x < ALIKE)


def open_row(cfg: Config, col: int) -> int:
    """Row of the open slot of a column: a diagonal, stretched when there are more rows than columns."""
    rows, cols = cfg.array.rows, cfg.array.cols
    return col % rows if cols >= rows else col * rows // cols


def pair_sites(slots, rows: int) -> list[tuple[int, int]]:
    """Neighbouring slots of the list that can hold a pair."""
    have = set(slots)
    return [(i, i + 1) for i in slots if i % rows % 2 and i % rows + 1 < rows and i + 1 in have]


def _pair_up(zone: list[int], part: list, rows: int, pairs: int, rng) -> tuple[dict, set]:
    """Random start with pairs: {slot: item} and the sites that hold a pair."""
    count: dict = {}
    for x in part:
        count[x] = count.get(x, 0) + 1
    twins = [x for x, n in count.items() if x[0].type in ("fet", "res", "cap") for _ in range(min(pairs, n // 2))]
    sites = pair_sites(zone, rows)
    if len(twins) > len(sites):
        raise ConfigError(f"array.pairs: {len(twins)} pairs do not fit in {len(sites)} places, use fewer")
    taken = rng.sample(sites, len(twins))
    place = {i: x for site, x in zip(taken, twins) for i in site}
    rest = list(part)
    for x in twins:
        rest.remove(x)
        rest.remove(x)
    place.update(zip((i for i in zone if i not in place), rest))
    return place, set(taken)


@lru_cache(maxsize=16)
def spread(cfg: Config) -> tuple[tuple[UnitSpec, bool], ...]:
    """(unit, spare) of every slot, in slot order."""
    rows, cols = cfg.array.rows, cfg.array.cols
    opens = {c * rows + open_row(cfg, c) for c in range(cols)} if cfg.array.open_per_column else set()
    place: dict[int, tuple[UnitSpec, bool]] = {i: (UnitSpec("open"), False) for i in opens}
    free = rows - (1 if opens else 0)
    items = [(u, False) for u in cfg.units]
    items += [(UnitSpec("open"), True)] * (cfg.free_slots - len(items))
    # Long devices first. Shorts fill up the wide columns, then everything else follows.
    items.sort(key=lambda x: (-_length(x[0]) if _length(x[0]) > LONG else 0, x[0].type != "short"))
    n_long = sum(_length(u) > LONG for u, _ in items)
    n_wide = -(-n_long // free)
    wide = sorted({int((k + 0.5) * cols / n_wide) for k in range(n_wide)}) if n_wide else []
    zones = [[c * rows + r for r in range(rows) for c in cs if c * rows + r not in opens]
             for cs in (wide, [c for c in range(cols) if c not in wide])]
    if cfg.monitors and all(u.type in ("fet", "short") for u, spare in items[len(zones[0]):] if not spare):
        for k, c in enumerate(c for c in range(cols) if c not in wide):
            place[c * rows + open_row(cfg, c)] = (cfg.monitors[k % len(cfg.monitors)], False)
    rng = random.Random(1)
    paired: set[tuple[int, int]] = set()
    for zone in zones:
        part, items = items[:len(zone)], items[len(zone):]
        rng.shuffle(part)
        if cfg.array.pairs:
            start, taken = _pair_up(zone, part, rows, cfg.array.pairs, rng)
            place.update(start)
            paired |= taken
        else:
            place.update(zip(zone, part))

    bits = range(bits_for(rows) + bits_for(cols))
    slot_at = {address(i, rows): i for i in range(rows * cols)}
    near = [[slot_at[a] for b in bits if (a := address(i, rows) ^ 1 << b) in slot_at]
            for i in range(rows * cols)]
    keys = {i: (u.key, s) for i, (u, s) in place.items()}
    spec = {(u.key, s): u for u, s in place.values()}
    alike = {(a, b): _alike(spec[a], spec[b]) for a in spec for b in spec}
    group: dict = {}
    for i, k in keys.items():
        if i not in opens or k[0] != "open::w0:l0:nf1:m1":
            group.setdefault(k, set()).add(i)

    def lines(k) -> float:
        g = [divmod(i, rows) for i in group[k]]
        n = len(g)
        cost = SAME_LINE * (2 * n - len({c for c, _ in g}) - len({r for _, r in g}))
        return cost + OFF_CENTRE * (abs(sum(c for c, _ in g) / n - (cols - 1) / 2)
                                    + abs(sum(r for _, r in g) / n - (rows - 1) / 2))

    def around(i) -> float:
        return SAME_READING * sum(alike[keys[i], keys[j]] for j in near[i])

    def swap(i, j) -> None:
        a, b = keys[i], keys[j]
        group[a].remove(i), group[b].remove(j)
        group[a].add(j), group[b].add(i)
        keys[i], keys[j] = b, a

    def try_sites(p, q) -> bool:
        """Exchange two neighbouring slots with two others, keep it if that helps."""
        ks, both = {keys[i] for i in p + q}, p + q
        cost = lambda: sum(lines(k) for k in ks) + sum(around(i) for i in both)
        old = cost()
        for i, j in zip(p, q):
            swap(i, j)
        if cost() < old - 1e-9:
            if (p in paired) != (q in paired):
                paired.symmetric_difference_update((p, q))
            return True
        for i, j in zip(p, q):
            swap(i, j)
        return False

    for _ in range(40):                       # exchange slots while that helps
        better = False
        for zone in zones:
            if cfg.array.pairs:
                sites = pair_sites(zone, rows)
                for p in rng.sample(sites, len(sites)):
                    for q in rng.sample(sites, min(12, len(sites))):
                        if p != q and (p in paired or q in paired) and try_sites(p, q):
                            better = True
                fixed = {i for p in paired for i in p}
                zone = [i for i in zone if i not in fixed]
            order = zone[:]
            rng.shuffle(order)
            for i in order:
                for j in rng.sample(zone, min(12, len(zone))):
                    if keys[i] == keys[j]:
                        continue
                    a, b = keys[i], keys[j]
                    old = lines(a) + lines(b) + around(i) + around(j)
                    swap(i, j)
                    if lines(a) + lines(b) + around(i) + around(j) < old - 1e-9:
                        better = True
                    else:
                        swap(i, j)
        if not better:
            break

    # In a column with a monitor, every slot needs another quiet FET on its own source bus as
    # baseline. Large arrays get there by chance; small ones need some more exchanges.
    held = {c for c in range(cols) if place[c * rows + open_row(cfg, c)][0].type == "fet"}
    bus = {k: _bus(u) for k, u in spec.items()}
    quiet = {k: u.type == "fet" and u.l >= QUIET_L for k, u in spec.items()}

    def lacking(c) -> int:
        if c not in held:
            return 0
        n = 0
        for b in ("sfn", "sfp"):
            on = [keys[i] for i in range(c * rows, (c + 1) * rows) if bus[keys[i]] == b]
            q = sum(quiet[k] for k in on)
            n += len(on) if q == 0 else q == 1
        return n

    fixed = {i for p in paired for i in p}
    pool = [i for i in zones[1] if i // rows in held and i not in fixed]
    for _ in range(20):
        short = [c for c in sorted(held) if lacking(c)]
        if not short:
            break
        for i in (i for i in pool if i // rows in short):
            best, choice = -1e-9, None
            for j in pool:
                a, b, ci, cj = keys[i], keys[j], i // rows, j // rows
                if a == b or ci == cj:
                    continue
                old = 100 * (lacking(ci) + lacking(cj)) + lines(a) + lines(b) + around(i) + around(j)
                swap(i, j)
                gain = 100 * (lacking(ci) + lacking(cj)) + lines(a) + lines(b) + around(i) + around(j) - old
                swap(i, j)
                if gain < best:
                    best, choice = gain, j
            if choice is not None:
                swap(i, choice)
    if any(lacking(c) for c in held):
        raise ConfigError("array.spread: no arrangement gives every slot a baseline in its column; "
                          "leave out `monitors` or add FETs with l of at least 0.5")
    return tuple((spec[keys[i]], keys[i][1]) for i in range(rows * cols))
