"""Minimal hierarchical netlist model: Subckt objects that render to SPICE.

A Subckt is identified by its name. Two different bodies under one name are an
error, so generated names must encode every parameter that changes the body.
"""
from __future__ import annotations

from dataclasses import dataclass, field


def num(x: float) -> str:
    return f"{x:.6g}"


def tag(x: float) -> str:
    """Number as a name fragment: 0.15 -> 0p15."""
    return num(x).replace(".", "p").replace("-", "m").replace("+", "")


@dataclass(frozen=True)
class Instance:
    name: str
    nets: tuple[str, ...]
    ref: "Subckt | str"
    params: tuple[tuple[str, object], ...] = ()

    def render(self) -> str:
        ref = self.ref if isinstance(self.ref, str) else self.ref.name
        params = "".join(
            f" {k}={v if isinstance(v, str) else num(v)}" for k, v in self.params
        )
        return f"{self.name} {' '.join(self.nets)} {ref}{params}"


@dataclass
class Subckt:
    name: str
    ports: tuple[str, ...]
    instances: list[Instance] = field(default_factory=list)
    comments: list[str] = field(default_factory=list)

    def add(self, name: str, ref: "Subckt | str", nets, **params) -> None:
        """Add an instance. `nets` is a {port: net} dict for a Subckt, or a
        sequence of nets for a PDK model named by string."""
        name = "X" + name
        if any(i.name == name for i in self.instances):
            raise ValueError(f"{self.name}: duplicate instance {name}")
        if isinstance(ref, Subckt):
            if set(nets) != set(ref.ports):
                raise ValueError(
                    f"{self.name}.{name}: ports {sorted(nets)} do not match "
                    f"{ref.name} {sorted(ref.ports)}"
                )
            nets = [nets[p] for p in ref.ports]
        self.instances.append(Instance(name, tuple(nets), ref, tuple(params.items())))

    def resistor(self, name: str, a: str, b: str, ohms: float) -> None:
        self.instances.append(Instance("R" + name, (a, b), num(ohms)))

    def body(self) -> str:
        lines = [f"* {c}" for c in self.comments]
        lines.append(f".subckt {self.name} {' '.join(self.ports)}")
        lines += [i.render() for i in self.instances]
        lines.append(f".ends {self.name}")
        return "\n".join(lines)

    def children(self) -> list["Subckt"]:
        return [i.ref for i in self.instances if isinstance(i.ref, Subckt)]


def render(*tops: Subckt) -> str:
    """Render the tops and everything below them, children first."""
    done: dict[str, str] = {}
    order: list[str] = []

    def visit(s: Subckt) -> None:
        for c in s.children():
            visit(c)
        text = s.body()
        if s.name not in done:
            done[s.name] = text
            order.append(s.name)
        elif done[s.name] != text:
            raise ValueError(f"two different subcircuits are both named {s.name}")

    for t in tops:
        visit(t)
    return "\n\n".join(done[n] for n in order) + "\n"
