"""Wire resistance of every slot, from Magic's extracted resistor network.

Each net is solved as a linear network. Parallel fingers of a switch carry equal
currents. Four numbers per slot come out, all in ohm:
  r_drain   drain force pad to DUT, without the two switches
  r_source  DUT to source force pad
  k_drain   drain sense tap to DUT, the error of the Kelvin connection
  k_source  the same at the source
simulation_netlist() writes the extracted circuit with ideal wires and all wire capacitance.
(Simulating the network in ngspice is not an option: with a node per finger it does not
settle, and two runs of one bias point differed by up to 3 % in current.)"""
from __future__ import annotations

import heapq
import re
from collections import defaultdict
from pathlib import Path

import numpy as np

from . import LayoutError

UNIT = {"f": 1e-15, "p": 1e-12, "a": 1e-18, "n": 1e-9, "u": 1e-6, "m": 1e-3, "k": 1e3, "": 1.0}
MIN_OHM = 1e-6
# F per um2 between metal 4 and metal 3 in Magic's technology file. Magic counts it under
# the top plate of a MiM capacitor too, although the capacitor itself is there.
PLATE = 84.03e-18


def value(text: str) -> float:
    m = re.fullmatch(r"([-+0-9.eE]+?)([a-z]?)", text)
    if not m:
        raise ValueError(f"not a number: {text!r}")
    return float(m[1]) * UNIT[m[2]]


def base(node: str) -> str:
    """Net name of a node that Magic split off a net."""
    return re.sub(r"\.[nt]\d+$|#$", "", node)


class Net:
    """One net, reduced to its device terminals and ports."""

    def __init__(self, links: list[tuple[str, str, float]], keep: set[str], max_degree: int = 12):
        g: dict[str, dict[str, float]] = defaultdict(dict)

        def link(a, b, s):
            g[a][b] = g[a].get(b, 0.0) + s
            g[b][a] = g[b].get(a, 0.0) + s
        for a, b, r in links:
            if a != b:
                link(a, b, 1 / max(r, MIN_OHM))
        # Star-mesh elimination of inner nodes, fewest neighbours first. It is exact.
        heap = [(len(v), n) for n, v in g.items() if n not in keep]
        heapq.heapify(heap)
        while heap:
            d, n = heapq.heappop(heap)
            if n not in g:
                continue
            if len(g[n]) != d:
                heapq.heappush(heap, (len(g[n]), n))
                continue
            if d > max_degree:
                break
            near = list(g.pop(n).items())
            total = sum(s for _, s in near)
            for a, _ in near:
                del g[a][n]
            for i, (a, ga) in enumerate(near):
                for b, gb in near[i + 1:]:
                    link(a, b, ga * gb / total)
            for a, _ in near:
                if a not in keep:
                    heapq.heappush(heap, (len(g[a]), a))
        self.index = {n: i for i, n in enumerate(g)}
        m = np.zeros((len(g),) * 2)
        for a, near in g.items():
            for b, s in near.items():
                m[self.index[a], self.index[a]] += s
                m[self.index[a], self.index[b]] -= s
        # A net floats as a whole. The added constant fixes its level and drops out of
        # every voltage difference.
        self.z = np.linalg.inv(m + 1 / len(g))

    def _mean(self, nodes) -> np.ndarray:
        v = np.zeros(len(self.index))
        for n in nodes:
            v[self.index[n]] += 1 / len(nodes)
        return v

    def drop(self, source, sink, a, b) -> float:
        """Voltage from nodes a to nodes b for 1 A from source to sink. Each argument is
        a list of nodes that share the current, or whose mean voltage is taken."""
        return float((self._mean(a) - self._mean(b)) @ self.z @ (self._mean(source) - self._mean(sink)))


class Wires:
    def __init__(self, path: Path):
        text = Path(path).read_text().replace("\n+", " ")
        self.fets, self.others, links, keep = [], [], defaultdict(list), set()
        self.lines, self.caps, self.head = [], defaultdict(float), []
        for line in text.splitlines():
            f = line.split()
            if not f:
                continue
            if f[0][0] == "R" and len(f) == 4:
                links[base(f[1])].append((f[1], f[2], value(f[3])))
            elif f[0] == ".subckt":
                keep.update(f[2:])
                self.head = f
            elif f[0][0] == "C":
                pair = tuple(sorted((base(f[1]), base(f[2]))))
                if pair[0] != pair[1]:
                    self.caps[pair] += value(f[3])
            elif f[0][0] in "XR":
                k = next(i for i, t in enumerate(f) if t.startswith("sky130_fd_pr__"))
                keep.update(f[1:k])
                (self.fets if "fet" in f[k] else self.others).append((f[k], f[1:k]))
                self.lines.append((f[0], f[1:k], f[k:]))
        self.links, self.keep, self.nets = links, keep, {}

    def net(self, name: str) -> Net:
        if name not in self.nets:
            self.nets[name] = Net(self.links[name], self.keep)
        return self.nets[name]

    def _through(self, gates: set[str], bus: str | None = None) -> list[tuple[str, str]]:
        """(bus side, other side) terminals of the 5 V FETs with one of these gates. Without
        a bus, all of them."""
        out = []
        for model, (d, g, s, _) in self.fets:
            if "g5v0d10v5" not in model or base(g) not in gates:
                continue
            for a, b in ((d, s), (s, d)):
                if bus is None or base(a) == bus:
                    out.append((a, b))
                    break
        return out

    def slot(self, i: int, source: str) -> dict[str, float] | None:
        """Resistances of one slot, or None if it has no two-terminal DC device."""
        gates = {f"sel{i}", f"selb{i}"}
        ds, ss = self._through(gates, "ds"), self._through(gates, "ss")
        if len(ds) != 2 or len(ss) != 2:
            raise LayoutError(f"slot {i}: sense switches not found in the extracted netlist")
        d = base(ds[0][1])
        dut = None
        for model, nodes in self.fets + self.others:
            if "g5v0d10v5" in model or "cap" in model or "generic" in model:
                continue
            two = (nodes[0], nodes[2]) if "fet" in model else (nodes[0], nodes[1])
            for a, b in (two, two[::-1]):
                if base(a) == d and base(b) == source:
                    dut = a, b
        if dut is None:
            return None
        force = [(b, a) for a, b in self._through(gates, d) if base(b) not in ("ds", "g")]
        column = base(force[0][0])
        feed = [(a, b) for m, (a, g, b, _) in self.fets if "g5v0d10v5" in m and
                {base(a), base(b)} == {"df", column}]
        pad = [a if base(a) == "df" else b for a, b in feed]
        foot = [b if base(a) == "df" else a for a, b in feed]
        slot_in, slot_out = [a for a, _ in force], [b for _, b in force]
        nd, ns = self.net(d), self.net(source)
        r = (self.net("df").drop(["df"], pad, ["df"], pad)
             + self.net(column).drop(foot, slot_in, foot, slot_in)
             + nd.drop(slot_out, [dut[0]], slot_out, [dut[0]]))
        return {"r_drain": r,
                "r_source": ns.drop([dut[1]], [source], [dut[1]], [source]),
                "k_drain": nd.drop(slot_out, [dut[0]], [b for _, b in ds], [dut[0]]),
                "k_source": ns.drop([dut[1]], [source], [dut[1]], [b for _, b in ss])}

    def supply(self, name: str) -> dict[str, float]:
        """Resistance from the pin of a supply net to its transistors, in ohm: the highest
        and the median for current drawn at one single transistor finger."""
        from scipy.sparse import csc_matrix
        from scipy.sparse.linalg import splu

        # Too many terminals for the dense matrix of Net, so this one stays sparse.
        at = {name: 0}
        i, j, g = [], [], []
        for a, b, r in self.links[name]:
            if a != b:
                p, q = at.setdefault(a, len(at)), at.setdefault(b, len(at))
                s = 1 / max(r, MIN_OHM)
                i += [p, q, p, q]
                j += [p, q, q, p]
                g += [s, s, -s, -s]
        solve = splu(csc_matrix((g, (i, j)), (len(at),) * 2)[1:, 1:]).solve   # pin at 0 V
        r = []
        for t in {f[k] for _, f in self.fets for k in (0, 2) if base(f[k]) == name}:
            e = np.zeros(len(at) - 1)
            e[at[t] - 1] = 1
            r.append(float(solve(e)[at[t] - 1]))
        return {"highest": max(r), "median": float(np.median(r))}

    def simulation_netlist(self, dst: Path, fill: bool = False) -> None:
        """Write the extracted circuit with ideal wires and all wire capacitance. fill: pieces of
        metal on no device are density fill. They count as grounded, which gives every wire at least
        the load that floating pieces would."""
        caps = dict(self.caps)
        for _, nodes, rest in self.lines:
            if "cap_mim_m3_1" in rest[0]:
                size = dict(t.split("=") for t in rest[1:])
                pair = tuple(sorted((base(nodes[0]), base(nodes[1]))))
                caps[pair] = caps.get(pair, 0) - PLATE * float(size["w"]) * float(size["l"])
                if caps[pair] < 0:
                    raise LayoutError(f"no plate capacitance to correct between {pair}")
        same: dict[tuple, int] = defaultdict(int)
        for _, nodes, rest in self.lines:
            same[tuple(base(n) for n in nodes), tuple(rest)] += 1
        out = [" ".join(self.head)]
        for k, ((nodes, rest), m) in enumerate(same.items()):
            if "res_generic" in rest[0]:       # a piece of metal, ngspice has no model for it
                out.append(f"Rm{k} {nodes[0]} {nodes[1]} 1e-3")
                continue
            if m > 1 and any(t.startswith("m=") for t in rest):
                raise LayoutError(f"device line already has a multiplier: {rest}")
            out.append(" ".join([f"X{k}", *nodes, *rest, *([f"m={m}"] if m > 1 else [])]))
        # A scrap of metal on no device has no DC level, which ngspice cannot solve.
        used = {n for nodes, _ in same for n in nodes} | set(self.head[2:])
        if fill:
            load: dict[tuple, float] = defaultdict(float)
            for pair, c in caps.items():
                pair = tuple(sorted(n if n in used else "vss" for n in pair))
                if pair[0] != pair[1]:
                    load[pair] += c
            caps = load
        caps = {pair: c for pair, c in caps.items() if used.issuperset(pair)}
        out += [f"C{k} {a} {b} {c:.5g}" for k, ((a, b), c) in enumerate(caps.items())]
        Path(dst).write_text("\n".join(out + [".ends"]) + "\n")
