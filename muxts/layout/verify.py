"""DRC, LVS and parasitic extraction with Magic, KLayout and Netgen.

Everything runs on the flattened core. Do not add `gds flatglob *` before `gds read`:
Magic then loads an empty cell and DRC reports zero errors. drc() therefore also checks
that the cell it looked at has the size of the drawn one."""
from __future__ import annotations

import os
import re
import subprocess
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import LayoutError
from .devices import PDK_ROOT, run_magic

NETGEN = Path(os.environ.get("MUXTS_NETGEN", "~/eda/tools/netgen/bin/netgen")).expanduser()
KLAYOUT = os.environ.get("MUXTS_KLAYOUT", "klayout")
DECK = PDK_ROOT / "sky130A/libs.tech/klayout/drc/sky130A_mr.drc"
SETUP = PDK_ROOT / "sky130A/libs.tech/netgen/sky130A_setup.tcl"

SUPPLIES = ("vss", "vsw", "vdd")   # kept ideal, they take most of the time
NEAR_ZERO = 100    # milliohm; Magic crashes at 10

LOAD = """gds read {gds}
load {top}
flatten {labels} {top}_flat
load {top}_flat
select top cell
"""


def _load(gds: Path, top: str, labels: bool) -> str:
    return LOAD.format(gds=Path(gds).resolve(), top=top, labels="" if labels else "-nolabels")


def drc(gds: Path, top: str, width: float, work: Path) -> dict[str, int]:
    """Full Magic rule deck. Returns the number of violations by rule text."""
    work.mkdir(parents=True, exist_ok=True)
    log = run_magic(_load(gds, top, False) + """
puts "BOX [box values]"
drc on
drc style drc(full)
drc check
drc catchup
foreach {why boxes} [drc listall why] { puts "RULE [llength $boxes] $why" }
puts "TOTAL [drc list count total]"
""", work)
    box = [int(v) for v in re.search(r"^BOX (.*)$", log, re.M)[1].split()]
    seen = (box[2] - box[0]) * 0.005
    if abs(seen - width) > 0.1:
        raise LayoutError(f"Magic saw a cell {seen:.2f} um wide, but {width:.2f} um was drawn")
    rules = {m[2]: int(m[1]) for m in re.finditer(r"^RULE (\d+) (.*)$", log, re.M)}
    total = int(re.search(r"^TOTAL (\d+)", log, re.M)[1])
    if bool(total) != bool(rules):
        raise LayoutError(f"Magic's DRC reports disagree: {total} errors, rules {rules}")
    return rules


def drc_tiled(gds: Path, top: str, work: Path, tile: float = 300.0, halo: float = 20.0, workers: int = 4) -> dict[str, int]:
    """drc() in windows of tile x tile um that run side by side, for chips with density fill. Every
    window is cut out with a border of halo um. Errors that lie in the border alone belong to the
    neighbour or come from the cut, and do not count. halo must exceed the reach of every rule."""
    import klayout.db as kdb
    work.mkdir(parents=True, exist_ok=True)
    ly = kdb.Layout()
    ly.read(str(gds))
    cell = ly.cell(top)
    b = cell.dbbox()
    nx, ny = max(1, round(b.width() / tile)), max(1, round(b.height() / tile))
    w, h = b.width() / nx, b.height() / ny
    jobs = []
    for i in range(nx):
        for j in range(ny):
            own = kdb.DBox(b.left + i * w, b.bottom + j * h, b.left + (i + 1) * w, b.bottom + (j + 1) * h)
            name = f"tile_{i}_{j}"
            cut = ly.cell(ly.clip(cell.cell_index(), own.enlarged(halo, halo)))
            cut.name = name
            opt = kdb.SaveLayoutOptions()
            opt.format = "GDS2"
            opt.select_cell(cut.cell_index())
            ly.write(str(work / f"{name}.gds"), opt)
            jobs.append((name, own, cut.dbbox()))

    def run(job) -> Counter:
        name, own, box = job
        folder = work / name
        folder.mkdir(exist_ok=True)
        log = run_magic(_load(work / f"{name}.gds", name, False) + """
puts "BOX [box values]"
drc on
drc style drc(full)
drc check
drc catchup
foreach {why boxes} [drc listall why] { foreach b $boxes { puts "ERR $b $why" } }
puts "TOTAL [drc list count total]"
""", folder)
        seen = [int(v) * 0.005 for v in re.search(r"^BOX (.*)$", log, re.M)[1].split()]
        if abs(seen[2] - seen[0] - box.width()) > 5 or abs(seen[3] - seen[1] - box.height()) > 5:   # Magic skips some layers
            raise LayoutError(f"Magic saw {seen} instead of {box} in {name}")
        errors = re.findall(r"^ERR (-?\d+) (-?\d+) (-?\d+) (-?\d+) (.*)$", log, re.M)
        if bool(int(re.search(r"^TOTAL (\d+)", log, re.M)[1])) != bool(errors):
            raise LayoutError(f"Magic's DRC reports disagree in {name}")
        return Counter(e[4] for e in errors if own.touches(kdb.DBox(*(int(v) * 0.005 for v in e[:4]))))
    with ThreadPoolExecutor(workers) as ex:
        return dict(sum(ex.map(run, jobs), Counter()))


def klayout_drc(gds: Path, top: str, work: Path) -> dict[str, int]:
    """The PDK's KLayout rule deck, all groups except seal ring. It checks the drawn implant
    layers, which Magic draws anew from its own device types and so cannot judge."""
    work.mkdir(parents=True, exist_ok=True)

    def group(name: str) -> list[str]:
        report = (work / f"{name}.xml").resolve()
        report.unlink(missing_ok=True)
        cmd = [KLAYOUT, "-b", "-r", str(DECK)]
        for k, v in (("input", Path(gds).resolve()), ("top_cell", top), ("report", report), (name, 1), ("thr", 1)):
            cmd += ["-rd", f"{k}={v}"]
        p = subprocess.run(cmd, cwd=work, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                           env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
        text = report.read_text() if report.exists() else ""
        if p.returncode or "</report-database>" not in text:
            raise LayoutError(f"KLayout DRC {name} failed: {(p.stdout + p.stderr)[-500:]}")
        items = text[text.index("<items>"):] if "<items>" in text else ""
        return re.findall(r"<category>'?(.*?)'?</category>", items)

    with ThreadPoolExecutor(4) as ex:
        found = [r for g in ex.map(group, ("feol", "beol", "offgrid", "floating_met")) for r in g]
    return dict(Counter(found))


def _metal_tech(work: Path, local: bool) -> Path:
    """Copy of the Magic technology in which source/drain diffusion and its contacts
    have almost no resistance, and likewise poly contacts, whose resistance the PDK's resistor
    models contain as rcon.

    Magic ties each transistor to one point of its diffusion. With the real sheet
    resistance (over 100 ohm per square) a wide device then seems to have tens of ohm in
    series that the real one, contacted along its whole width, does not have. This copy
    keeps everything from local interconnect upwards. With local=False local interconnect and
    its contacts to metal 1 are taken out as well: what is left is the wiring that this
    generator draws, without the contacts inside the PDK's device cells."""
    src = (PDK_ROOT / "sky130A/libs.tech/magic/sky130A.tech").read_text()
    pat = r"^(\s*(?:resist\s+\(\*(?:mv)?[np]diff|contact\s+(?:(?:mv)?[np]d(?:c|ic)|pc),)[^\n]*?\s)\d+[ \t]*$"
    text, n = re.subn(pat, rf"\g<1>{NEAR_ZERO}", src, flags=re.M)
    if n < 24:
        raise LayoutError(f"only {n} diffusion entries found in the Magic technology")
    if not local:
        text, n = re.subn(r"^(\s*(?:resist\s+\(allli\)/locali|contact\s+mcon)\s+)\d+[ \t]*$",
                          rf"\g<1>{NEAR_ZERO}", text, flags=re.M)
        if n < 2:
            raise LayoutError("local interconnect not found in the Magic technology")
    out = work / "sky130A.tech"          # the file name must match the technology name
    out.write_text(text)
    return out


def extract(gds: Path, top: str, work: Path, resistance: bool = False, tolerance: int = 10,
            local: bool = True, supply: str = "", caps: bool = False) -> Path:
    """Netlist for LVS, or with resistance=True one with parasitic R. The latter
    comes with a second one, TOP.c.spice, without R but with the capacitance between nets:
    next to resistors Magic writes all capacitance to ground.
    caps=True writes the second one and the one for LVS. local: see _metal_tech. supply: resistance of this supply net only, instead of all
    nets but the supplies."""
    work.mkdir(parents=True, exist_ok=True)
    out = work / f"{top}.{'rc' if resistance else 'lvs'}.spice"
    s = _load(gds, top, True)
    if caps:
        out = work / f"{top}.c.spice"
        s += f"extract all\next2spice lvs\next2spice -o {(work / f'{top}.lvs.spice').resolve()}\next2spice cthresh 0.01\n"
    elif resistance:
        s = f"tech load {_metal_tech(work, local).resolve()} -noprompt -override\n" + s
        s += f"""extract all
ext2sim labels on
ext2sim
extresist tolerance {tolerance}
extresist {"include " + supply if supply else "ignore " + " ".join(SUPPLIES)}
extresist all
ext2spice lvs
ext2spice cthresh 0.01
ext2spice extresist off
ext2spice -o {(work / f"{top}.c.spice").resolve()}
ext2spice cthresh infinite
ext2spice extresist on
"""
    else:
        s += "extract no all\nextract all\next2spice lvs\n"
    run_magic(s + f"ext2spice -o {out.resolve()}", work)
    if not out.exists():
        raise LayoutError(f"Magic wrote no netlist for {top}")
    return out


def lvs(layout: Path, schematic: Path, top: str, work: Path) -> tuple[bool, str]:
    """Compare netlists. True only for a unique match including the top-level pins."""
    report = work / f"{top}.lvs.txt"
    p = subprocess.run([str(NETGEN), "-batch", "lvs", f"{layout.resolve()} {top}_flat",
                        f"{schematic.resolve()} {top}", str(SETUP), str(report.resolve())],
                       cwd=work, stdin=subprocess.DEVNULL, capture_output=True, text=True)
    text = report.read_text() if report.exists() else p.stdout + p.stderr
    final = text.rsplit("Final result:", 1)[-1].strip()
    ok = (final.startswith("Circuits match uniquely") and "Property errors" not in text
          and "property errors" not in final.lower() and "**Mismatch**" not in text)
    return ok, final.splitlines()[0] if final else "no result"
