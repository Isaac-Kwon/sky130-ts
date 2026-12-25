# muxts: SKY130 multiplexed test structure generator

English | [한국어](README.ko.md)

Generates the SPICE netlist and core GDS of a test structure from a configuration file. NMOS, PMOS, resistor and capacitor devices are selected one at a time and measured through shared pads. The GDS has no pads, ESD protection or density fill, so it cannot be submitted for fabrication as is.

## Usage

```sh
pip install -r requirements.txt            # ngspice 42 is also required
scripts/setup_pdk.sh ~/pdk                 # PDK models (open_pdks 1.0.471, hash checked)
export SKY130_NGSPICE=~/pdk/share/pdk/sky130A/libs.tech/ngspice

python -m muxts characterize configs/default.yaml   # only after adding a new device or switch
python -m muxts build configs/default.yaml          # writes out/muxts20/, no simulator needed
python -m pytest                                    # T0
python sim/run_all.py && python sim/report.py       # T1 to T4, reports/summary.md
python scripts/draw_floorplan.py configs/default.yaml reports/floorplan.png  # floorplan estimate
```

To produce the layout as well:

```sh
scripts/setup_layout.sh ~/pdk              # Magic, Netgen and the PDK layout files (hash checked)
export PDK_ROOT=~/pdk/share/pdk MUXTS_MAGIC=~/pdk/magic/bin/magic MUXTS_NETGEN=~/pdk/netgen/bin/netgen
python scripts/check_layout.py configs/array256.yaml              # write the GDS, run DRC and LVS
python scripts/extract_layout.py configs/default.yaml             # parasitic extraction
python scripts/extract_layout.py configs/array256.yaml            # about 15 minutes
python sim/postlayout.py out/muxts20/extract out/muxts256/extract
python scripts/draw_layout.py configs/array256.yaml out/muxts256/layout/muxts256.gds out/layout.png
```

`build` writes the netlist (`.spice`), the address map (`address_map.csv`) and the table of limits (`limits.md`).

GDS files are not kept in this repository. `scripts/check_layout.py` generates them.

## Making changes

| To do this | Edit |
|---|---|
| Change device sizes, device types or array size | `configs/*.yaml` |
| Place many W and L combinations at once | `sweep: {w: [...], l: [...]}` on a unit |
| Place the same device several times | `repeat: n` on a unit |
| Change where open slots go | `array.open_per_column` (default true: row 0 of every column is an open slot) |
| Change switch strength | `switch.force` (per slot) and `switch.column` (per column), the number of parallel slices |
| Add a PDK device model | The table in `muxts/primitives.py` |
| Add a new kind of unit | Add a class in `muxts/units.py`, register it in `UNITS`, and add its name to `UNIT_TYPES` in `config.py` |

None of these require changes to the decoder or array code. The logic layout is drawn from the netlist automatically, so it needs no edits either. To draw a new kind of unit in the GDS, also add it to `layout/dut.py`.

## Structure

| File | Role |
|---|---|
| `primitives.py` | The only place that knows PDK model names, size ranges and voltage limits |
| `cells.py` | INV, NAND, T-gate, level shifter |
| `units.py` | Test units, all with the same ports |
| `decoder.py`, `array.py` | Decoder generation, address assignment and bus connections |
| `characterize.py`, `headroom.py` | Switch Ron and DUT current characterization, headroom verdicts |
| `build.py` | Writes the output files and disclaimers |
| `layout/` | Core GDS. `core.py` assembles the core, `switch.py` draws switches, `logic.py` routes logic, `dut.py` places devices, `verify.py` runs DRC and LVS, `wires.py` computes wire resistance |

The drain bus has two stages. The horizontal trunk connects only to the selected column through a column switch, so leakage from the other columns does not reach the pad. An address is `column << number of row bits | row`.

### What the layout does not draw

These stop with an error: `dnw`, FETs with `nf` or `m` other than 1, resistors with `m` other than 1, `cap_mim_m3_2`, and devices taller than one row.

### Pads

| Pad | Purpose |
|---|---|
| `df`, `ds` | Drain force and sense |
| `g` | Gate |
| `sfn` | Source force for NMOS, resistors and capacitors. Connected directly, without a switch |
| `sfp` | Source and N-well force for PMOS. Connected directly, without a switch |
| `ss` | Source sense |
| `a*`, `en` | Address and enable (1.8 V) |
| `vdd`, `vsw`, `vss` | 1.8 V, 5 V, ground |

`sfn` and `sfp` must stay separate. PMOS devices are measured with the source raised to 2.8 V. On a merged bus, that would put 2.8 V between gate and source of the unselected 1.8 V NMOS devices.

## Headroom and disclaimers

The Ron of a T-gate peaks near the middle of its supply range. For each unit, `headroom.py` computes the pad voltage needed with the worst Ron over 5 corners, 3 temperatures and VSW ±10%.

- **PASS**: the force switch drop stays within `max_drop` over the whole DUT range, and the pads stay within the supply range.
- The source shift caused by source bus wiring is limited to `max_source_lift` (0.1 V).
- Resistors are also checked against the PDK current density limit (500 µA/µm).
- **LIMITED**: the allowed current and usable voltage range are written to the netlist header, the address map and the table of limits. The build fails unless the unit has a `waiver: "reason"`.

### Limits that always apply

- If the sense loop opens, a 1.8 V DUT can be overstressed. Set the SMU voltage compliance before enabling a slot.
- The total leakage of the unselected slots sets the smallest measurable current. Subtract the reading of the open slot in the **same column**. The column switches cut off all other columns, so the leakage differs from column to column. The figures are in `reports/summary.md`, which `sim/report.py` generates.
- Small capacitances are buried in bus parasitics. Subtract the reading of the open slot in the same column. At 125 °C, measure capacitors below about 0.5 pF at 1 MHz: at 100 kHz leakage adds more than 2 % error in the 256-slot array.
- Change the address only while `en` is low. Changing it while `en` is high connects two DUTs at once.
- Keep `sfn` at 0 V when measuring PMOS devices.
- NMOS bodies are tied to the substrate. `dnw: true` ties the body to the source, but the deep n-well diodes are not modeled.
- `guard_ring` is only a label. The layout always draws guard rings around FETs and resistors.
- The sense taps sit on metal 1 and 2 of the device. The contacts and local interconnect inside the PDK device cell stay in the measurement. `sim/postlayout.py` writes the values of every slot to `reports/data/postlayout.json`.
- Above 1 µA and with the open slot subtracted, the added error stays within 1 % for FETs and 0.5 % for resistors in the TT 27 °C, SS 125 °C and FF -40 °C runs. At SF 125 °C, high-value resistors exceed 0.5 % at their lowest currents. Without the subtraction, small currents at 125 °C are off by tens of percent.
- All results come from SPICE models. Mismatch and silicon verification are not included.
