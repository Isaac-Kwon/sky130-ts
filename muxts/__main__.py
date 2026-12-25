"""python -m muxts characterize|build CONFIG [--data FILE] [--out DIR]"""
import argparse
import sys

from . import build, characterize, config, headroom, sim


def main() -> int:
    ap = argparse.ArgumentParser(prog="muxts")
    ap.add_argument("command", choices=("characterize", "build"))
    ap.add_argument("config")
    ap.add_argument("--data", default="data/characterization.json")
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    try:
        cfg = config.load(a.config)
        if a.command == "characterize":
            characterize.characterize(cfg, a.data)
            print(f"wrote {a.data}")
        else:
            out = build.build(cfg, characterize.load(a.data), a.out or f"out/{cfg.name}")
            print(f"wrote {out}")
    except (config.ConfigError, headroom.MissingData, build.HeadroomError, sim.SimError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


sys.exit(main())
