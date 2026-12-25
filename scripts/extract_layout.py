"""Extract parasitic resistance and capacitance for sim/postlayout.py.

usage: python scripts/extract_layout.py CONFIG [--columns 11 15] [--out DIR]
Writes NAME.red.spice: resistance on the nets that carry DC current, capacitance on all."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from muxts import config  # noqa: E402
from muxts.layout import core, reduce, verify  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("config")
    ap.add_argument("--columns", type=int, nargs="*", help="fill only these columns with slots")
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    cfg = config.load(a.config)
    out = Path(a.out or f"out/{cfg.name}/extract")
    out.mkdir(parents=True, exist_ok=True)
    built = core.build(cfg, out, only=a.columns)
    gds = out / f"{cfg.name}.gds"
    built.layout.write(str(gds))
    rc = verify.extract(gds, cfg.name, out, resistance=True)
    dst = out / f"{cfg.name}.red.spice"
    print(dst, reduce.reduce(rc, dst))
    return 0


if __name__ == "__main__":
    sys.exit(main())
