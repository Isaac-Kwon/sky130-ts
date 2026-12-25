"""CMOS logic rows drawn from the netlist, so that the two cannot drift apart.

Each N/P pair of a leaf cell becomes one column. Sources on a supply go straight out to
the rail on M1. Every other terminal goes into the channel on M1 and meets its net on a
horizontal M2 track. Where an N and a P terminal of different nets share an x position,
the net of the N terminal must take the lower track."""
from __future__ import annotations

import itertools
from dataclasses import dataclass

from ..primitives import PREFIX
from ..spice import Subckt
from . import LayoutError
from .devices import Library
from .geom import Canvas
from .switch import HALF, SD, Frame, gate_contact, mid

GAP = 0.5        # between the diffusions of neighbouring columns
TRACK = 0.52
JOG = 0.3        # moves the terminals of a short device away from its gate contact


@dataclass(frozen=True)
class Dev:
    model: str
    w: float
    l: float
    nf: int
    strips: tuple[str, ...]
    gate: str

    @property
    def width(self) -> float:
        return self.nf * (self.l + SD) + SD

    @property
    def short(self) -> bool:
        return self.l < 0.3


@dataclass(frozen=True)
class Column:
    n: Dev | None
    p: Dev | None

    @property
    def shift(self) -> float:
        """Offset of the P device. Pairs with different lengths stand side by side,
        because their terminals would not line up."""
        return self.n.width + 0.4 if self.n and self.p and self.n.l != self.p.l else 0.0

    @property
    def width(self) -> float:
        return max(self.n.width if self.n else 0, self.shift + self.p.width if self.p else 0)


_unique = itertools.count()


def columns(sub: Subckt, nets: dict[str, str]) -> list[Column]:
    """Flatten a logic netlist into columns. `nets` maps its ports to outside nets."""
    out, fets = [], {"n": [], "p": []}
    here = next(_unique)                  # keeps inner nets of repeated cells apart
    name = lambda n: nets.get(n, f"{here}.{n}")
    for i in sub.instances:
        if isinstance(i.ref, Subckt):
            out += columns(i.ref, {p: name(n) for p, n in zip(i.ref.ports, i.nets)})
            continue
        p, model = dict(i.params), i.ref.removeprefix(PREFIX)
        d, g, s, _ = (name(n) for n in i.nets)
        nf = int(p.get("m", 1))
        strips = tuple(s if k % 2 == 0 else d for k in range(nf + 1))
        fets[model[0]].append(Dev(model, p["w"], p["l"], nf, strips, g))
    if len(fets["n"]) != len(fets["p"]):
        raise LayoutError(f"{sub.name}: N and P devices do not pair up")
    return [Column(n, p) for n, p in zip(fets["n"], fets["p"])] + out


def _tracks(spans, below, count: int) -> dict[str, int]:
    """Lowest free track for each net, after every net that must lie below it."""
    done, used = {}, [[] for _ in range(count)]
    todo = sorted(spans, key=lambda n: spans[n][0])
    while todo:
        ready = [n for n in todo if all(b in done for b in below.get(n, ()))]
        if not ready:
            raise LayoutError(f"track order has a cycle among {todo}")
        n = ready[0]
        lo = max([done[b] + 1 for b in below.get(n, ())], default=0)
        a, b = spans[n]
        for t in range(lo, count):
            if all(b < u0 or a > u1 for u0, u1 in used[t]):
                break
        else:
            raise LayoutError(f"the channel has too few tracks for net {n}")
        used[t].append((a - 0.3, b + 0.3))
        done[n] = t
        todo.remove(n)
    return done


def row(c: Canvas, lib: Library, fr: Frame, x: float, cols: list[Column],
        ext: list[tuple[str, float]], order: tuple[tuple[str, str], ...] = (),
        starts: list[float] | None = None) -> dict[str, float]:
    """Draw columns from x to the right and route them. ext lists (net, x) points that
    must be reachable on M2; the result maps each net to its track's y. order lists
    (lower, upper) net pairs. starts overrides the column positions."""
    pins: dict[str, list[tuple[float, str, float]]] = {}
    for k, col in enumerate(cols):
        x0 = starts[k] if starts else x
        for pol, d in (("n", col.n), ("p", col.p)):
            if d:
                _device(c, lib, fr, x0 + (col.shift if pol == "p" else 0), pol, d, pins)
        x = x0 + col.width + GAP
    spans = {}
    for net, pts in pins.items():
        xs = [q[0] for q in pts] + [e for n, e in ext if n == net]
        spans[net] = (min(xs) - 0.2, max(xs) + 0.2)
    for net, _ in ext:
        if net not in spans:
            raise LayoutError(f"net {net} is not in this row")
    below: dict[str, set[str]] = {}
    for lo, hi in order:
        below.setdefault(hi, set()).add(lo)
    flat = [(net, *q) for net, pts in pins.items() for q in pts]
    for a, xa, sa, _ in flat:
        for b, xb, sb, _ in flat:
            if a != b and sa == "n" and sb == "p" and abs(xa - xb) < SD + 0.09:
                below.setdefault(b, set()).add(a)
    y0, y1 = fr.yn1 + 0.9, fr.yp0 - 0.9
    tr = _tracks(spans, below, int((y1 - y0) / TRACK + 1e-6) + 1)
    ys = {n: round(y0 + t * TRACK, 3) for n, t in tr.items()}
    for net, pts in pins.items():
        y = ys[net]
        c.rect("m2", spans[net][0], y - 0.15, spans[net][1], y + 0.15)
        for px, _, py in pts:
            c.rect("m1", px - HALF, py, px + HALF, y)
            c.rect("m1", px - 0.13, y - 0.16, px + 0.13, y + 0.16)
            c.rect("via1", px - 0.075, y - 0.075, px + 0.075, y + 0.075)
    return ys


def width(cols: list[Column]) -> float:
    return sum(c.width + GAP for c in cols)


def _device(c: Canvas, lib: Library, fr: Frame, x: float, pol: str, d: Dev, pins) -> None:
    up = pol == "n"
    ring = d.model == "pfet_01v8"       # needs a well of its own, tied to its source
    if up:
        y0, y1 = fr.yn1 - d.w, fr.yn1
        inner, rail, supply = y1, mid(fr.vss), "vss"
    else:
        y0 = fr.yp0 + (0.3 if ring else 0)
        y1 = y0 + d.w
        inner, rail, supply = y0, mid(fr.vsw), "vsw"
    name = lib.fet(d.model, d.w, d.l, d.nf, ring=ring)
    if ring:  # turned over, so that its gate contact faces the channel
        lib.place(c, name, x + d.width, y1, 2)
    else:
        lib.place(c, name, x, y0)
    pitch = d.l + SD
    for i, net in enumerate(d.strips):
        xs = x + SD / 2 + i * pitch
        if d.short:
            xj = xs - JOG if i == 0 else xs + JOG
            c.rect("m1", min(xs, xj) - HALF, y0, max(xs, xj) + HALF, y1)
            xs = xj
        if net == supply:
            c.rect("m1", xs - HALF, rail, xs + HALF, inner)
        else:
            pins.setdefault(net, []).append((xs, pol, inner))
        if ring and i == 0:
            yt = y0 - 0.835               # lower side of the ring, on the source's net
            c.rect("mcon", xs - 0.085, yt - 0.085, xs + 0.085, yt + 0.085)
    for i in range(d.nf):
        xg = x + SD + d.l / 2 + i * pitch
        if ring:
            pins.setdefault(d.gate, []).append((xg, pol, inner - 0.2))
        else:
            g0, g1 = gate_contact(c, xg, inner, up, d.l)
            pins.setdefault(d.gate, []).append((xg, pol, mid((g0, g1))))
