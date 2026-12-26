# muxts: SKY130 먹스 선택형 테스트 구조 생성기

[English](README.md) | 한국어

NMOS, PMOS, 저항, 커패시터를 공용 패드로 하나씩 골라 측정하는 테스트 구조의 SPICE 넷리스트와 코어 GDS를 설정 파일에서 생성합니다. 준비된 크기는 탐침 패드, ESD 보호, 밀도 채움이 있는 칩으로도 만들 수 있습니다. 실 링, 칩 ID, 셔틀의 사전 검사가 빠져 있으므로 그대로 제출할 수 없습니다.

## 사용법

```sh
pip install -r requirements.txt            # ngspice 42도 필요합니다
scripts/setup_pdk.sh ~/pdk                 # PDK 모델 (open_pdks 1.0.471, 해시 확인)
export SKY130_NGSPICE=~/pdk/share/pdk/sky130A/libs.tech/ngspice

python -m muxts characterize configs/default.yaml   # 새 소자나 스위치를 넣었을 때만
python -m muxts build configs/default.yaml          # out/muxts20/ 생성, 시뮬레이터 불필요
python -m pytest                                    # T0
python sim/run_all.py && python sim/report.py       # T1~T4, reports/summary.md
python scripts/draw_floorplan.py configs/default.yaml reports/floorplan.png  # 플로어플랜 추정
```

레이아웃까지 만들려면 다음을 더 실행합니다.

```sh
sudo apt install klayout                   # 두 번째 DRC용 (0.28로 시험), PATH에 없으면 MUXTS_KLAYOUT 지정
scripts/setup_layout.sh ~/pdk              # Magic, Netgen과 PDK의 레이아웃 파일 (해시 확인)
export PDK_ROOT=~/pdk/share/pdk MUXTS_MAGIC=~/pdk/magic/bin/magic MUXTS_NETGEN=~/pdk/netgen/bin/netgen
python scripts/check_layout.py configs/array256.yaml              # GDS 생성, DRC, 안테나, LVS 검사
python scripts/build_chip.py 256                                  # 코어에 패드, ESD, 밀도 채움 추가: GDS, 검사, 추출
python sim/chip.py 256 out/muxts256/chip                          # 그 칩으로 확인 반복
python sim/esd.py                                                 # 방전, 클램프, 패드 누설 시뮬레이션
python scripts/extract_layout.py configs/default.yaml             # 코어의 기생 추출
python scripts/extract_layout.py configs/array256.yaml
python sim/postlayout.py out/muxts20/extract out/muxts256/extract  # 몇 시간 걸리며 단계별로 나눠 실행 가능
python sim/extract.py run run256 report            # 시뮬레이션 측정값에서 DC 파라미터 추출, reports/extraction.md
python scripts/draw_layout.py configs/array256.yaml out/muxts256/layout/muxts256.gds out/layout.png
```

`build`는 넷리스트(`.spice`), 주소표(`address_map.csv`), 한계표(`limits.md`)를 만듭니다.

GDS 파일은 이 레포에 두지 않습니다. 코어는 `scripts/check_layout.py`로, 칩은 `scripts/build_chip.py`로 생성합니다.

## 준비된 크기

모든 명령은 설정 파일 대신 칸 수만 받아도 됩니다: `python -m muxts build 1024`. 어느 크기든 소자 종류는 같고 반복 수가 다릅니다.

| 칸 | 행 × 열 | FET과 저항의 반복 수 | 소자마다 이웃한 짝 | 코어 | 패드 포함 칩 |
|---|---|---|---|---|---|
| 64 | 8 × 8 | 1, L = 0.18 µm 제외 | – | 0.48 × 0.36 mm | 1.13 × 0.70 mm |
| 128 | 16 × 8 | 2 | – | 0.53 × 0.58 mm | 1.13 × 0.93 mm |
| 256 | 16 × 16 | 4 | – | 0.95 × 0.58 mm | 1.13 × 0.93 mm |
| 512 | 32 × 16 | 8 | 3 | 1.03 × 1.02 mm | 1.13 × 1.37 mm |
| 1024 | 32 × 32 | 16 | 6 | 1.97 × 1.03 mm | 2.06 × 1.38 mm |

`sim/sizes.py`가 크기마다 디코더, 전류 오차, 커패시터 오차를 확인합니다. 설정 파일은 `configs/array*.yaml`이며, 소자를 바꾸려면 하나를 복사해서 고치세요.

## 바꾸는 방법

| 하고 싶은 일 | 고칠 곳 |
|---|---|
| 소자 크기, 종류, 배열 크기 변경 | `configs/*.yaml` |
| W와 L 조합을 한 번에 배치 | 유닛에 `sweep: {w: [...], l: [...]}` |
| 같은 소자를 여러 번 배치 | 유닛에 `repeat: n` |
| open 칸 배치 변경 | `array.open_per_column` (기본 true: 열마다 open 칸 하나, `monitors`를 쓰면 FET 열에서는 표준 MOS로 바뀜) |
| 배열이 스스로 상태를 점검하게 하기 | `array.spread: true`로 두면 [자가 점검](#자가-점검)에 맞춰 유닛을 흩어 놓습니다. 끄면 목록 순서대로 놓이고 open 칸은 0번 행에 옵니다 |
| 패드와 ESD 보호 변경 | 설정 파일의 `pads:` (패드 열림, 간격, 다이오드와 클램프 크기). `enabled: false`면 코어만 나옴 |
| 스위치 강도 변경 | `switch.force` (칸마다), `switch.column` (열마다). 슬라이스 병렬 개수 |
| 새 PDK 소자 모델 추가 | `muxts/primitives.py`의 표 |
| 새 유닛 종류 추가 | `muxts/units.py`에 클래스 추가 후 `UNITS`에 등록, `config.py`의 `UNIT_TYPES`에 이름 추가 |

디코더와 배열 코드는 어느 경우에도 고치지 않습니다. 로직 레이아웃은 넷리스트에서 자동으로 그리므로 따로 고칠 필요가 없습니다. 새 유닛 종류를 GDS로 그리려면 `layout/dut.py`에도 추가해야 합니다.

## 구조

| 파일 | 역할 |
|---|---|
| `primitives.py` | PDK 모델명, 크기 범위, 전압 한계를 아는 유일한 곳 |
| `cells.py` | INV, NAND, T-gate, 레벨시프터 |
| `units.py` | 테스트 유닛. 모두 같은 포트를 씀 |
| `decoder.py`, `array.py` | 디코더 생성, 주소 배정과 버스 연결 |
| `arrange.py`, `health.py` | 자가 점검용 배치, 점검 측정 목록, 고장 진단 |
| `characterize.py`, `headroom.py` | 스위치 Ron과 DUT 전류 측정, 헤드룸 판정 |
| `esd.py` | 패드 순서, 패드 다이오드, 입력 필터, 전원 클램프 |
| `build.py` | 출력 파일과 disclaimer 작성 |
| `layout/` | 코어 GDS. `core.py`가 전체 조립, `switch.py`가 스위치, `logic.py`가 로직 배선, `dut.py`가 소자 배치, `verify.py`가 DRC와 LVS, `antenna.py`와 `latchup.py`가 안테나 비율, 탭 거리, 금속 밀도 검사, `wires.py`가 배선 저항 계산. `pads.py`가 패드 블록, `chip.py`가 코어와의 연결, `fill.py`가 PDK 밀도 채움 |

드레인 버스는 2단입니다. 가로 간선에서 열 스위치를 거쳐 선택한 열로만 이어지므로 다른 열의 누설이 패드로 오지 않습니다. 주소는 `열 << 행 비트 수 | 행`입니다.

### 레이아웃이 그리지 않는 것

`dnw`, `nf`나 `m`이 1이 아닌 FET, `m`이 1이 아닌 저항, `cap_mim_m3_2`, 한 줄 높이를 넘는 소자는 오류로 멈춥니다.

### 패드

| 패드 | 용도 |
|---|---|
| `df`, `ds` | 드레인 force, sense |
| `g` | 게이트 |
| `sfn` | NMOS, 저항, 커패시터의 소스 force. 스위치 없이 직결 |
| `sfp` | PMOS의 소스와 N-well force. 스위치 없이 직결 |
| `ss` | 소스 sense |
| `a*`, `en` | 주소와 enable (1.8 V) |
| `vdd`, `vsw`, `vss` | 1.8 V, 5 V, 접지 |

`sfn`과 `sfp`는 반드시 분리합니다. PMOS는 소스를 2.8 V로 올려 측정하는데, 버스를 합치면 꺼져 있는 1.8 V NMOS의 게이트와 소스 사이에 2.8 V가 걸립니다.

패드는 코어 아래의 2 × 11 블록 하나이며 열림 60 µm, 간격 100 µm입니다. 모든 크기에서 같으므로 탐침 카드 하나로 잴 수 있습니다.

| 줄 | 왼쪽부터 |
|---|---|
| 위 | `df` `sfn` `sfp` `ds` `ss` `g` `vss` `vsw` `vdd` `en` `vss` |
| 아래 | `a0`부터 `a9`, `vss`. 그 크기에서 쓰지 않는 주소 패드는 `vss`에 묶음 |

### ESD 보호

- 신호 패드마다 `vsw`와 `vss`로 가는 다이오드가 하나씩 있습니다. `ds`, `ss`, `g`, `en`, 주소 패드에는 약 600 Ω 직렬 저항과 작은 다이오드 한 쌍이 더 있습니다. `df`, `sfn`, `sfp`는 소자 전류가 흐르므로 저항이 없습니다.
- `vsw`와 `vss` 사이의 클램프 4개, `vdd`와 `vss` 사이의 클램프 1개가 방전 전류를 흘립니다.
- **`vsw`를 가장 먼저 켜고 가장 나중에 끄세요.** 패드가 `vsw`보다 높으면 다이오드를 통해 `vsw`로 전류가 흐릅니다.
- 전원은 10 µs 이상에 걸쳐 올리세요. 약 1 µs 안에 올리면 방전으로 보고 클램프가 켜집니다.
- 목표는 1 kV HBM이며 시뮬레이션(`sim/esd.py`)으로만 확인했습니다. 이 소자들의 공개된 ESD 실측 데이터가 없어 등급은 말할 수 없습니다.

### 밀도 채움

`build_chip.py`가 PDK의 `generate_fill.py`로 채우고 `check_density.py`로 확인합니다. 측정 대상 소자 위는 비웁니다. PDK 채움만으로는 스위치 사이에서 local interconnect, metal 5, 큰 배열에서는 metal 1까지 기준보다 모자라므로 이 층들은 `fill.py`가 더 촘촘히 채웁니다. 힘 패드의 넓은 metal 4 배선 옆에서는 채움을 다시 뺍니다. 50 µm 구역마다 금속이 77 %를 넘으면 안 되기 때문입니다.

## 자가 점검

`array.spread: true`이면(`array256.yaml`에서 사용) 소자 데이터를 믿기 전에 DC 측정만으로 구조가 정상인지 확인할 수 있습니다.

- 열마다 한 칸은 누설 보정에 쓰는 기준 칸입니다. 이 칸들은 대각선에 놓여 열마다, 행마다 하나씩 있습니다. 모두 0번 행에 두면 0번 행 선이 끊어져도 드러나지 않습니다.
- `monitors`는 FET만 있는 열의 기준 칸에 표준 MOS를 넣습니다. 켜면 칩 안의 산포를 보여주고, 끄면 open 칸을 대신합니다. 끈 상태의 누설은 125 °C에서 0.2 nA 미만이고, SF 125 °C에서 보정한 전류의 오차는 실제 open을 쓴 경우와 같습니다. 저항이나 커패시터가 있는 열은 open 칸을 그대로 둡니다.
- 같은 소자는 서로 다른 행에 놓이고, FET과 커패시터는 열도 서로 다릅니다. 긴 저항은 면적을 줄이려고 3개 열에 모읍니다.
- 주소가 1비트 다른 칸끼리는 전류가 뚜렷하게 다른 소자를 둡니다. 주소선이 고착되면 측정값이 바뀝니다.
- `array.pairs`는 흩어 놓은 반복 소자에 더해, 같은 열의 이웃한 칸에 같은 소자를 짝으로 놓습니다. 값은 소자마다 둘 짝의 수입니다. 짝 안의 차이에는 칩 전체의 경향이 섞이지 않으므로 칸마다 무작위로 생기는 차이가 드러납니다. 이 차이는 보정할 수 없고 산포로만 나타낼 수 있습니다. 짝이 되는 칸은 `address_map.csv`의 `pair_slot`에 있고, 두 소자는 약 28 µm 떨어져 있습니다.

`python -m muxts health configs/array256.yaml`은 측정마다 바이어스, 기대 전류, 허용 범위를 적은 `health_check.csv`를 만듭니다. 전류 제한은 5 mA로 두고 다음 순서로 측정하세요.

1. `quick` 행을 측정합니다. 모델에 넣은 주소, 행, 열, 게이트, 힘 경로의 고착, 단락, 단선이 하나라도 있으면 드러납니다. 모두 범위 안이면 본 측정으로 넘어갑니다.
2. 범위를 벗어난 값이 있으면 측정값을 `health.diagnose`에 넣습니다. 원인이 되는 선을 알려주거나, 그 칸 자체가 나쁘다고 알려줍니다.
3. `short` 칸에서 `df`에서 `sfn`으로 1 mA를 흘립니다. `ds`와 `ss`의 전압이 같아야 하고, 패드 전압과 sense 전압의 차이를 전류로 나누면 경로 저항입니다. 다른 칸도 측정하면서 같은 방법으로 볼 수 있습니다.

기대값과 두 배 넘게 차이 나야 이상으로 봅니다. 그보다 작은 스위치 열화는 빠른 점검이 아니라 3번의 경로 저항에서 보입니다. 여러 고장이 겹친 경우는 다루지 않습니다. 주소선 둘의 단락은 위치를 찾아내지만, 측정값이 "low wins"와 "high wins"에 똑같이 맞을 수 있습니다.

## 헤드룸과 disclaimer

T-gate의 Ron은 전원 중간 부근에서 가장 커집니다. `headroom.py`는 5개 코너, 3개 온도, VSW ±10% 중 가장 나쁜 Ron으로 유닛마다 필요한 패드 전압을 계산합니다.

- **PASS**: DUT 전 구간에서 force 스위치 강하가 `max_drop` 이내이고 패드가 전원 범위 안에 있습니다.
- 소스 버스 배선 때문에 소스가 움직이는 양도 `max_source_lift`(0.1 V)로 제한합니다.
- 저항은 PDK 전류 밀도 한계(500 µA/µm)도 함께 확인합니다.
- **LIMITED**: 허용 전류와 사용 가능한 전압 범위를 넷리스트 헤더, 주소표, 한계표에 적습니다. 유닛에 `waiver: "사유"`가 없으면 빌드가 실패합니다.

### 항상 적용되는 한계

- sense 루프가 열리면 1.8 V DUT에 과전압이 걸릴 수 있습니다. 슬롯을 켜기 전에 SMU 전압 제한을 설정하세요.
- 꺼진 슬롯들의 누설 합이 최소 측정 전류를 정합니다. 반드시 게이트를 끈 상태로 **같은 열**의 기준 칸 값을 빼세요. 기준 칸은 open 칸이거나, 표준 MOS가 그 자리에 있는 열에서는 L이 0.5 µm 이상인 같은 종류의 다른 FET입니다. `array.column_open`과 `address_map.csv`의 `baseline_slot` 열이 알려줍니다. 다른 열의 누설은 열 스위치가 끊으므로 열마다 값이 다릅니다. 수치는 `sim/report.py`가 만드는 `reports/summary.md`에 있습니다.
- 작은 커패시턴스는 버스 기생에 묻힙니다. 같은 열의 open 슬롯 값을 빼세요. 125 °C에서는 커패시터를 1 MHz로 재세요. 최악 코너(SF 125 °C, 256칸)에서 100 kHz로 재면 누설 때문에 20 × 20 µm MiM은 6 %, 5 × 20 µm MiM은 35 % 틀립니다.
- 주소는 `en`이 low일 때만 바꾸세요. high에서 바꾸면 두 DUT가 동시에 연결됩니다.
- PMOS를 측정할 때 `sfn`은 0 V로 두세요.
- NMOS 바디는 기판에 고정됩니다. `dnw: true`는 바디를 소스에 묶지만 deep n-well 다이오드는 모델링하지 않습니다.
- `guard_ring`은 표시용입니다. 레이아웃은 FET과 저항에 항상 가드링을 그립니다.
- sense 탭은 소자의 금속 1, 2에 붙습니다. PDK 소자 셀 안의 컨택과 local interconnect 저항은 측정값에 남습니다. 칸별 값은 `sim/postlayout.py`가 `reports/data/postlayout.json`에 적습니다.
- FET을 스윕할 때는 장비가 sense 패드에서 VDS를 맞추게 하세요. force 패드에 전압만 걸면 접선법 Vt가 최대 16 mV, Ron이 34 % 달라집니다(TT 27 °C). `reports/extraction.md`를 보세요.
- 약 100 °C를 넘으면 꺼진 sense 스위치 전체의 누설 때문에 sense 전압이 밀립니다. 가장 나쁜 코너에서 512칸은 약 1 mV, 1024칸은 약 2 mV입니다. 기준 FET을 게이트를 끈 채로 선택해 sense 전압과 force 전압의 차이를 읽고, 이후 측정값에서 빼세요. 크기별 효과는 `reports/summary.md`에 있습니다.
- 패드가 있으면 꺼진 게이트 스위치 전체의 누설이 게이트 패드의 직렬 저항으로도 흐릅니다. 1024칸, SF 125 °C에서 게이트 전압이 약 0.8 mV 밀립니다. 문턱 아래 전류에서는 1.1 %, 최대 전류에서는 0.05 %의 오차입니다.
- open 슬롯을 빼고 1 µA 이상이면 추가 오차는 TT 27 °C, SS 125 °C, FF -40 °C에서 FET 1 %, 저항 0.5 % 이내입니다. SF 125 °C에서는 고저항이 가장 작은 전류에서 0.5 %를 넘습니다. 빼지 않으면 125 °C의 작은 전류는 수십 % 틀릴 수 있습니다.
- 모든 결과는 SPICE 모델 기반입니다. 미스매치와 실리콘 검증은 포함하지 않습니다.
