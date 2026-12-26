"""Device cells from the PDK's own Magic generator. No device is drawn by hand."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import klayout.db as kdb

from ..spice import tag
from . import LayoutError
from .geom import LAYERS

PDK_ROOT = Path(os.environ.get("PDK_ROOT", "~/eda/pdk/x/share/pdk")).expanduser()
MAGIC = Path(os.environ.get("MUXTS_MAGIC", "~/eda/tools/magic/bin/magic")).expanduser()
RCFILE = PDK_ROOT / "sky130A/libs.tech/magic/sky130A.magicrc"

SCRIPT = """snap internal
proc gen {name dev args} {
  load $name -silent
  box values 0 0 0 0
  magic::gencell sky130::sky130_fd_pr__$dev X1 {*}$args
  flatten -nolabels ${name}_f
  load ${name}_f
  gds write $name.gds
}
"""


def run_magic(script: str, cwd: Path) -> str:
    """Run a Tcl script in Magic without a display and return its output."""
    path = Path(cwd) / "run.tcl"
    path.write_text(script + "\nputs DONE_OK\nquit -noprompt\n")
    p = subprocess.run([str(MAGIC), "-dnull", "-noconsole", "-rcfile", str(RCFILE), "run.tcl"],
                       cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                       env={**os.environ, "PDK_ROOT": str(PDK_ROOT)})
    log = p.stdout + p.stderr
    if "DONE_OK" not in log:
        raise LayoutError(f"Magic stopped early:\n{log[-3000:]}")
    return log


class Library:
    """Collects device requests. Cells are generated in one Magic run on first use."""

    def __init__(self, layout: kdb.Layout, workdir: Path):
        self.layout, self.dir = layout, Path(workdir)
        self.requests: dict[str, tuple[str, str]] = {}
        self.cells: dict[str, kdb.Cell] = {}
        self.waiting: list[tuple] = []

    def fet(self, model: str, w: float, l: float, nf: int = 1, ring: bool = False) -> str:
        """Bare FET (gate contacts are added by the caller) or one with a guard ring
        and a gate contact at the top."""
        name = f"{model}_w{tag(w)}_l{tag(l)}_nf{nf}" + ("_ring" if ring else "")
        opt = "guard 1 topc 1 botc 0" if ring else "guard 0 topc 0 botc 0"
        self.requests[name] = (model, f"w {w:g} l {l:g} nf {nf} {opt}")
        return name

    def fet_ringed(self, model: str, w: float, l: float, nf: int, both: bool = False) -> str:
        """FET of nf fingers, each w wide, in a guard ring. Gate contacts at the top, or at both ends."""
        name = f"{model}_f{tag(w)}_l{tag(l)}_nf{nf}_{'tb' if both else 't'}"
        self.requests[name] = (model, f"w {w:g} l {l:g} nf {nf} guard 1 topc 1 botc {int(both)}")
        return name

    def diode(self, model: str, w: float, l: float, n: int) -> str:
        """n strips, l wide and w high, stacked, with a ring of the other type around each."""
        name = f"{model}_w{tag(w)}_l{tag(l)}_n{n}"
        self.requests[name] = (model, f"w {l:g} l {w:g} nx 1 ny {n} doverlap 1")
        return name

    def res(self, model: str, l: float) -> str:
        name = f"{model}_l{tag(l)}"
        self.requests[name] = (model, f"l {l:g} guard 1")
        return name

    def cap(self, model: str, w: float, l: float) -> str:
        name = f"{model}_w{tag(w)}_l{tag(l)}"
        self.requests[name] = (model, f"w {w:g} l {l:g}")
        return name

    def place(self, canvas, name: str, x: float, y: float, rot: int = 0) -> None:
        """Place a device now or, if its cell does not exist yet, when generate() runs."""
        self.waiting.append((canvas, name, x, y, rot))

    def generate(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        todo = {n: r for n, r in self.requests.items() if not (self.dir / f"{n}.gds").exists()}
        if todo:
            run_magic(SCRIPT + "\n".join(f"gen {n} {d} {o}" for n, (d, o) in todo.items()), self.dir)
        for n in self.requests:
            if n not in self.cells:
                self.cells[n] = self._load(n)
        for canvas, name, x, y, rot in self.waiting:
            canvas.place(self.cells[name], x, y, rot)
        self.waiting.clear()

    def _load(self, name: str) -> kdb.Cell:
        """Copy the cell with its diffusion (or, without one, its outline) at 0, 0."""
        src = kdb.Layout()
        src.read(str(self.dir / f"{name}.gds"))
        top = src.top_cell()
        ref = top.dbbox_per_layer(src.layer(*LAYERS["diff"]))
        ref = top.dbbox() if ref.empty() else ref
        out = self.layout.create_cell(name)
        shift = kdb.DTrans(-ref.left, -ref.bottom)
        for info in src.layer_infos():
            dst = out.shapes(self.layout.layer(info))
            for s in top.begin_shapes_rec(src.layer(info)):
                if not s.shape().is_text():
                    p = s.shape().polygon.transformed(s.trans()).to_dtype(src.dbu)
                    dst.insert(p.transformed(shift))
        return out

    def __getitem__(self, name: str) -> kdb.Cell:
        return self.cells[name]
