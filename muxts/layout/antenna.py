"""Process antenna check with KLayout's netlist engine.

While a layer is etched, the wiring finished so far collects charge that can only leave
through the gates connected to it, or through diffusion. For every layer the collecting area of each
net, with all higher layers still missing, is compared with its gate area. The limits
are those in the PDK's Magic technology file. (Magic's own `antennacheck` is not used:
it reported nothing on a layout with a fault put in on purpose.)"""
from __future__ import annotations

from pathlib import Path

import klayout.db as kdb

from .geom import LAYERS

# In process order: layer, thickness in um for sidewall area or 0 for top area, ratio limit
# without diffusion, and what each um2 of connected diffusion adds to it.
STEPS = (("poly", 0.18, 50, 0), ("licon", 0, 3, 0), ("li", 0.1, 75, 450), ("mcon", 0, 3, 18),
         ("m1", 0.36, 400, 400), ("via1", 0, 3, 18), ("m2", 0.36, 400, 400), ("via2", 0, 6, 36),
         ("m3", 0.845, 400, 400), ("via3", 0, 6, 36), ("m4", 0.845, 400, 400),
         ("via4", 0, 6, 36), ("m5", 1.26, 400, 400))


def check(gds: Path) -> dict[str, int]:
    """Number of nets above the limit, by layer. Empty when clean."""
    ly = kdb.Layout()
    ly.read(str(gds))
    top, found = ly.top_cell(), {}
    for n in range(len(STEPS)):
        l2n = kdb.LayoutToNetlist(kdb.RecursiveShapeIterator(ly, top, []))
        l2n.threads = 4
        layer = {k: l2n.make_layer(ly.layer(*LAYERS[k]), k) for k in ("diff", *(s[0] for s in STEPS[:n + 1]))}
        gate = layer["poly"] & layer["diff"]
        active = layer["diff"] - layer["poly"]
        l2n.register(gate, "gate")
        l2n.register(active, "active")
        for r in (*layer.values(), gate, active):
            l2n.connect(r)
        l2n.connect(gate, layer["poly"])
        for (lower, *_), (upper, *_) in zip(STEPS[:n], STEPS[1:n + 1]):
            l2n.connect(layer[lower], layer[upper])
        if "licon" in layer:
            l2n.connect(active, layer["licon"])
        l2n.extract_netlist()
        name, thick, limit, relief = STEPS[n]
        bad = l2n.antenna_check(gate, 1.0, 0.0, layer[name], 0.0 if thick else 1.0, thick, limit,
                                [[active, float(relief)]] if relief else [])
        if bad.count():
            found[name] = bad.count()
    return found
