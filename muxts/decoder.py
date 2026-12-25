"""L3: row/column decoder generated from the array shape.

EN gates every row, so EN low deselects all slots. The column switches carry no
current then, so they may stay on. Address lines may glitch
through other codes, so they must change only while EN is low.
"""
from __future__ import annotations

from . import cells
from .spice import Subckt

RAILS = {"vsw": "vsw", "vss": "vss"}


def bits_for(n: int) -> int:
    return (n - 1).bit_length()


def and_tree(s: Subckt, prefix: str, inputs: list[str], out: str, drive: int = 2) -> None:
    """AND of any number of inputs, from NAND gates of at most three inputs."""
    level = 0
    while len(inputs) > 3:
        groups = [inputs[i:i + 3] for i in range(0, len(inputs), 3)]
        nxt = []
        for k, g in enumerate(groups):
            if len(g) == 1:
                nxt.append(g[0])
                continue
            net = f"{prefix}_t{level}_{k}"
            and_tree(s, f"{prefix}_{level}_{k}", g, net)
            nxt.append(net)
        inputs, level = nxt, level + 1
    if len(inputs) == 1:
        s.add(f"{prefix}_b0", cells.inv(), {"a": inputs[0], "y": f"{prefix}_n", **RAILS})
    else:
        pins = {f"a{i}": net for i, net in enumerate(inputs)}
        s.add(f"{prefix}_nand", cells.nand(len(inputs)), {**pins, "y": f"{prefix}_n", **RAILS})
    s.add(f"{prefix}_inv", cells.inv(drive), {"a": f"{prefix}_n", "y": out, **RAILS})


def decoder(rows: int, cols: int) -> Subckt:
    """Ports: a0.. (row bits first, then column bits), en, one line per row and per
    column. Address = col * 2**row_bits + row. Each slot combines its two lines."""
    rb, cb = bits_for(rows), bits_for(cols)
    addr = [f"a{i}" for i in range(rb + cb)]
    outs = [f"row{r}" for r in range(rows)] + [f"col{c}" for c in range(cols)]
    s = Subckt(f"dec_{rows}x{cols}", tuple(addr + ["en"] + outs + ["vsw", "vss"]))
    for a in addr:
        s.add(f"{a}_n", cells.inv(4), {"a": a, "y": f"{a}b", **RAILS})
        s.add(f"{a}_p", cells.inv(4), {"a": f"{a}b", "y": f"{a}t", **RAILS})

    def literals(value: int, bits: int, base: int) -> list[str]:
        return [f"a{base + b}{'t' if value >> b & 1 else 'b'}" for b in range(bits)]

    for r in range(rows):  # a row line drives one slot per column
        and_tree(s, f"row{r}", literals(r, rb, 0) + ["en"], f"row{r}", max(2, cols // 2))
    for c in range(cols):
        and_tree(s, f"col{c}", literals(c, cb, rb) or ["en"], f"col{c}", max(2, rows // 2))
    return s


def address(slot: int, rows: int) -> int:
    c, r = divmod(slot, rows)
    return (c << bits_for(rows)) + r
