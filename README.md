# muxts: SKY130 multiplexed test structure generator

English | [한국어](README.ko.md)

Generates the SPICE netlist and core GDS of a test structure from a configuration file. NMOS, PMOS, resistor and capacitor devices are selected one at a time and measured through shared pads. The ready-made sizes also come as a chip with probe pads, ESD protection and density fill. A seal ring, a chip ID and the shuttle's own precheck are still missing, so the GDS cannot be submitted for fabrication as is.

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
sudo apt install klayout                   # second DRC (0.28 tested); set MUXTS_KLAYOUT if it is not on the PATH
scripts/setup_layout.sh ~/pdk              # Magic, Netgen and the PDK layout files (hash checked)
export PDK_ROOT=~/pdk/share/pdk MUXTS_MAGIC=~/pdk/magic/bin/magic MUXTS_NETGEN=~/pdk/netgen/bin/netgen
python scripts/check_layout.py configs/array256.yaml              # write the GDS, run DRC, antenna and LVS checks
python scripts/build_chip.py 256                                  # core with pads, ESD protection and density fill: GDS, checks, extraction
python sim/chip.py 256 out/muxts256/chip                          # repeat the checks on that chip
python sim/esd.py                                                 # discharge, clamp and pad leakage simulation
python scripts/extract_layout.py configs/default.yaml             # parasitic extraction of the core
python scripts/extract_layout.py configs/array256.yaml            # about 25 minutes
python sim/postlayout.py out/muxts20/extract out/muxts256/extract  # a few hours; steps can be run one by one
python sim/extract.py run run256 report            # DC parameters from the simulated readings, reports/extraction.md
python scripts/draw_layout.py configs/array256.yaml out/muxts256/layout/muxts256.gds out/layout.png
```

`build` writes the netlist (`.spice`), the address map (`address_map.csv`) and the table of limits (`limits.md`).

GDS files are not kept in this repository. `scripts/check_layout.py` generates that of the core, `scripts/build_chip.py` that of the chip.

## Ready-made sizes

Every command takes a configuration file or just a number of slots: `python -m muxts build 1024`. All sizes hold the same devices and differ in the number of copies.

| Slots | Rows × columns | Copies of each FET and resistor | Neighbouring pairs of each device | Core | Chip with pads |
|---|---|---|---|---|---|
| 64 | 8 × 8 | 1, without L = 0.18 µm | – | 0.48 × 0.36 mm | 1.13 × 0.70 mm |
| 128 | 16 × 8 | 2 | – | 0.53 × 0.58 mm | 1.13 × 0.93 mm |
| 256 | 16 × 16 | 4 | – | 0.95 × 0.58 mm | 1.13 × 0.93 mm |
| 512 | 32 × 16 | 8 | 3 | 1.03 × 1.02 mm | 1.13 × 1.37 mm |
| 1024 | 32 × 32 | 16 | 6 | 1.97 × 1.03 mm | 2.06 × 1.38 mm |

`sim/sizes.py` checks the decoder, the current error and the capacitor error of each size. The files are `configs/array*.yaml`; copy one to change the devices.

## Making changes

| To do this | Edit |
|---|---|
| Change device sizes, device types or array size | `configs/*.yaml` |
| Place many W and L combinations at once | `sweep: {w: [...], l: [...]}` on a unit |
| Place the same device several times | `repeat: n` on a unit |
| Change where open slots go | `array.open_per_column` (default true: every column has one open slot; `monitors` replaces it by a standard MOS in columns of FETs) |
| Let the array check itself | `array.spread: true` spreads the units as described under [Self check](#self-check). Otherwise they follow the order of the list and open slots sit in row 0 |
| Change pads and ESD protection | `pads:` in the configuration (pad opening, pitch, diode and clamp size). `enabled: false` gives the core only |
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
| `arrange.py`, `health.py` | Self-checking placement, list of check readings, fault diagnosis |
| `characterize.py`, `headroom.py` | Switch Ron and DUT current characterization, headroom verdicts |
| `esd.py` | Pad order, pad diodes, input filters, supply clamps |
| `build.py` | Writes the output files and disclaimers |
| `layout/` | Core GDS. `core.py` assembles the core, `switch.py` draws switches, `logic.py` routes logic, `dut.py` places devices, `verify.py` runs DRC and LVS, `antenna.py` and `latchup.py` check antenna ratios, tap distance and metal density, `wires.py` computes wire resistance. `pads.py` draws the pad block, `chip.py` joins it to the core, `fill.py` runs the PDK's density fill |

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

The pads form one block of 2 × 11 below the core, 60 µm openings at a 100 µm pitch. It is the same for every size, so one probe card fits all:

| Row | Pads from left to right |
|---|---|
| Upper | `df` `sfn` `sfp` `ds` `ss` `g` `vss` `vsw` `vdd` `en` `vss` |
| Lower | `a0` to `a9`, `vss`. Address pads that a size does not need are tied to `vss` |

### ESD protection

- Every signal pad has a diode to `vsw` and one to `vss`. `ds`, `ss`, `g`, `en` and the address pads also have a series resistor of about 600 Ω and a second, small diode pair. `df`, `sfn` and `sfp` carry the device current and have no resistor.
- Four clamps between `vsw` and `vss` and one between `vdd` and `vss` conduct a discharge.
- **Switch `vsw` on first and off last.** A pad above `vsw` feeds it through its diode.
- Raise the supplies in 10 µs or more. A rise within about 1 µs looks like a discharge and turns the clamps on.
- The target is 1 kV HBM, checked by simulation only (`sim/esd.py`). No measured stress data for these devices are public, so no rating can be given.

### Density fill

`build_chip.py` runs the PDK's `generate_fill.py` and checks the result with `check_density.py`. Fill stays off the devices under test. The PDK's fill leaves local interconnect, metal 5 and, in the large arrays, metal 1 below the limit between the switches, so `fill.py` fills these layers more densely. Beside the wide metal 4 straps of the force pads it takes fill out again, because at most 77 % metal is allowed in any 50 µm window.

## Self check

With `array.spread: true` (used by `array256.yaml`) DC readings alone show whether the structure works, before any device data is trusted.

- One slot of every column is the baseline whose reading is subtracted. These slots sit on a diagonal, one per column and one per row. With all of them in row 0, a dead row 0 line would go unnoticed.
- `monitors` puts a standard MOS into the baseline slot of every column that holds only FETs. Switched on, it shows the spread over the chip. Switched off, it replaces the open slot: it leaks less than 0.2 nA at 125 °C, and at SF 125 °C the corrected currents have the same error as with a real open slot. Columns with resistors or capacitors keep a real open slot.
- `array.pairs` puts so many pairs of every device in neighbouring slots of one column, on top of the copies spread over the array. The difference within a pair is free of trends across the chip, so it shows the random mismatch between cells. That mismatch cannot be calibrated away, only described by its spread. `pair_slot` in `address_map.csv` names the partner. The two devices are about 28 µm apart.
- Other copies of a device sit in different rows, and FETs and capacitors also in different columns. Long resistors share three columns to save area.
- Slots whose addresses differ in one bit hold devices with clearly different currents, so a stuck address line changes the readings.

`python -m muxts health configs/array256.yaml` writes `health_check.csv`: bias, expected current and allowed range of each reading. Set the current limit to 5 mA. Take the readings in this order:

1. The `quick` rows. Together they show every single stuck, shorted or dead address, row, column, gate or force line that the model covers. If all are in range, go on to measure.
2. If some are out of range, pass the readings to `health.diagnose`. It names the line that explains them, or the slots that are bad by themselves.
3. On the `short` slots, force 1 mA from `df` to `sfn`. `ds` and `ss` must read the same voltage, and pad minus sense voltage divided by the current is the path resistance. On any other slot the same subtraction works while it is measured.

A reading counts as wrong when it is off by more than a factor of two. Slow degradation of a switch below that shows in the path resistance of step 3, not in the quick check. Combinations of several faults are not covered. A short between two address lines is located, but the readings may fit "low wins" and "high wins" equally well.

## Headroom and disclaimers

The Ron of a T-gate peaks near the middle of its supply range. For each unit, `headroom.py` computes the pad voltage needed with the worst Ron over 5 corners, 3 temperatures and VSW ±10%.

- **PASS**: the force switch drop stays within `max_drop` over the whole DUT range, and the pads stay within the supply range.
- The source shift caused by source bus wiring is limited to `max_source_lift` (0.1 V).
- Resistors are also checked against the PDK current density limit (500 µA/µm).
- **LIMITED**: the allowed current and usable voltage range are written to the netlist header, the address map and the table of limits. The build fails unless the unit has a `waiver: "reason"`.

### Limits that always apply

- If the sense loop opens, a 1.8 V DUT can be overstressed. Set the SMU voltage compliance before enabling a slot.
- The total leakage of the unselected slots sets the smallest measurable current. Subtract the reading of the baseline slot in the **same column**, with the gate off. That is the open slot or, where a standard MOS took its place, another FET of the same type with L of at least 0.5 µm; `array.column_open` names it, and so does the `baseline_slot` column of `address_map.csv`. The column switches cut off all other columns, so the leakage differs from column to column. The figures are in `reports/summary.md`, which `sim/report.py` generates.
- Small capacitances are buried in bus parasitics. Subtract the reading of the open slot in the same column. At 125 °C, measure capacitors at 1 MHz. At 100 kHz leakage adds 6 % to a 20 × 20 µm MiM and 35 % to a 5 × 20 µm one in the worst corner (SF 125 °C, 256 slots).
- Change the address only while `en` is low. Changing it while `en` is high connects two DUTs at once.
- Keep `sfn` at 0 V when measuring PMOS devices.
- NMOS bodies are tied to the substrate. `dnw: true` ties the body to the source, but the deep n-well diodes are not modeled.
- `guard_ring` is only a label. The layout always draws guard rings around FETs and resistors.
- The sense taps sit on metal 1 and 2 of the device. The contacts and local interconnect inside the PDK device cell stay in the measurement. `sim/postlayout.py` writes the values of every slot to `reports/data/postlayout.json`.
- For FET sweeps, let the instrument hold VDS at the sense pads. With plain voltages on the force pads, the tangent Vt moves by up to 16 mV and Ron by 34 % (TT 27 °C). See `reports/extraction.md`.
- Above about 100 °C the leakage of all off sense switches shifts the sensed voltages, by about 1 mV with 512 slots and 2 mV with 1024 slots in the worst corner. Select the baseline FET with its gate off, read sense minus force voltage, and subtract that from later readings. `reports/summary.md` shows the effect for each size.
- With pads, the leakage of all off gate switches also flows through the series resistor of the gate pad. With 1024 slots at SF 125 °C this shifts the gate by about 0.8 mV, which is 1.1 % of a subthreshold current and 0.05 % at full current.
- Above 1 µA and with the open slot subtracted, the added error stays within 1 % for FETs and 0.5 % for resistors in the TT 27 °C, SS 125 °C and FF -40 °C runs. At SF 125 °C, high-value resistors exceed 0.5 % at their lowest currents. Without the subtraction, small currents at 125 °C are off by tens of percent.
- All results come from SPICE models. Mismatch and silicon verification are not included.
