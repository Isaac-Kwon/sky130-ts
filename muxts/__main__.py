"""python -m muxts characterize|build|health CONFIG [--data FILE] [--out DIR]
health writes the readings of the self check, see health.py."""
import argparse
import sys
from pathlib import Path

from . import build, characterize, config, headroom, health, sim


def main() -> int:
    ap = argparse.ArgumentParser(prog="muxts")
    ap.add_argument("command", choices=("characterize", "build", "health"))
    ap.add_argument("config")
    ap.add_argument("--data", default="data/characterization.json")
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    try:
        cfg = config.load(a.config)
        if a.command == "characterize":
            characterize.characterize(cfg, a.data)
            print(f"wrote {a.data}")
        elif a.command == "health":
            p = health.plan(cfg, health.reference(cfg, Path(a.data).parent / "health.json"))
            out = Path(a.out or f"out/{cfg.name}")
            out.mkdir(parents=True, exist_ok=True)
            health.write(p, out / "health_check.csv")
            print("\n".join([*health.summary(p), f"wrote {out / 'health_check.csv'}"]))
        else:
            out = build.build(cfg, characterize.load(a.data), a.out or f"out/{cfg.name}")
            print(f"wrote {out}")
    except (config.ConfigError, headroom.MissingData, build.HeadroomError, sim.SimError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


sys.exit(main())
