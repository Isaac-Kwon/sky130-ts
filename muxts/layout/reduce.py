"""Shrink an extracted RC netlist so that ngspice can solve it.

Nodes that touch only parasitic resistors are removed one at a time with the star-mesh
transform, which leaves every DC current and voltage at the other nodes unchanged. The
capacitance of a removed node moves to its neighbour with the lowest resistance, so the
total capacitance of a net is kept while its position becomes approximate."""
from __future__ import annotations

import heapq
import re
from collections import defaultdict
from pathlib import Path

from ..spice import num

UNIT = {"f": 1e-15, "p": 1e-12, "a": 1e-18, "n": 1e-9, "u": 1e-6, "m": 1e-3, "k": 1e3, "": 1.0}
MIN_OHM = 1e-6


def value(text: str) -> float:
    m = re.fullmatch(r"([-+0-9.eE]+?)([a-z]?)", text)
    if not m:
        raise ValueError(f"not a number: {text!r}")
    return float(m[1]) * UNIT[m[2]]


def base(node: str) -> str:
    """Net name of a node that Magic split off a net."""
    return re.sub(r"\.[nt]\d+$", "", node)


def reduce(src: Path, dst: Path, max_degree: int = 12,
           quiet: tuple[str, ...] = ("vss", "vsw", "vdd", "ds", "ss", "g"),
           min_channels: int = 16) -> dict[str, int]:
    """Keep resistance only on nets that carry DC current: those with at least
    min_channels transistor terminals, which the force switches bring, except the nets
    in `quiet`. All other nets become ideal. Without this the supply mesh alone is most
    of the netlist."""
    text = src.read_text().replace("\n+", " ")
    count: dict[str, int] = defaultdict(int)
    for line in text.splitlines():
        f = line.split()
        if len(f) > 5 and f[0][0] == "X" and "fet" in f[5]:
            for t in (f[1], f[3]):
                count[base(t)] += 1
    force = {n for n, k in count.items() if k >= min_channels} - set(quiet)
    text = re.sub(r"(\S+)\.[nt]\d+\b", lambda m: m[0] if m[1] in force else m[1], text)
    g: dict[str, dict[str, float]] = defaultdict(dict)
    caps, keep, other = [], set(), []

    def link(a: str, b: str, s: float) -> None:
        g[a][b] = g[a].get(b, 0.0) + s
        g[b][a] = g[b].get(a, 0.0) + s

    n_r = 0
    for line in text.splitlines():
        f = line.split()
        if not f:
            continue
        if line[0] == "R" and len(f) == 4:
            n_r += 1
            if f[1] != f[2]:
                link(f[1], f[2], 1 / max(value(f[3]), MIN_OHM))
        elif line[0] == "C" and len(f) == 4:
            caps.append((f[1], f[2], value(f[3])))
        else:
            other.append(line)
            if line[0] in "XR":
                keep.update(t for t in f[1:] if "=" not in t)
            elif line.startswith(".subckt"):
                keep.update(f[2:])
    moved: dict[str, str] = {}
    heap = [(len(v), n) for n, v in g.items() if n not in keep]
    heapq.heapify(heap)
    while heap:
        d, n = heapq.heappop(heap)
        if n not in g or len(g[n]) != d:
            if n in g and len(g[n]) <= max_degree:
                heapq.heappush(heap, (len(g[n]), n))
            continue
        if d > max_degree:
            break
        near = g.pop(n)
        total = sum(near.values())
        if near:
            moved[n] = max(near, key=near.get)
        items = list(near.items())
        for a, _ in items:
            del g[a][n]
        for i, (a, ga) in enumerate(items):
            for b, gb in items[i + 1:]:
                link(a, b, ga * gb / total)
        for a, _ in items:
            if a not in keep:
                heapq.heappush(heap, (len(g[a]), a))

    def home(n: str) -> str:
        while n in moved:
            n = moved[n]
        return n

    merged: dict[tuple[str, str], float] = defaultdict(float)
    for a, b, c in caps:
        a, b = sorted((home(a), home(b)))
        if a != b:
            merged[a, b] += c
    out = [x for x in other if not x.startswith((".ends", ".end"))]
    rs = [(a, b, s) for a, v in g.items() for b, s in v.items() if a < b]
    out += [f"Rp{i} {a} {b} {num(1 / s)}" for i, (a, b, s) in enumerate(rs)]
    out += [f"Cp{i} {a} {b} {num(c)}" for i, ((a, b), c) in enumerate(merged.items())]
    dst.write_text("\n".join(out + [".ends", ""]))
    return {"resistors_in": n_r, "resistors": len(rs), "capacitors_in": len(caps),
            "capacitors": len(merged)}
