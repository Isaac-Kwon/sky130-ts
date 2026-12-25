# muxts: SKY130 먹스 선택형 테스트 구조 생성기

[English](README.md) | 한국어

NMOS, PMOS, 저항, 커패시터를 공용 패드로 하나씩 골라 측정하는 테스트 구조의 SPICE 넷리스트와 코어 GDS를 설정 파일에서 생성합니다. GDS에는 패드, ESD, 밀도 채움이 없으므로 그대로 제출할 수 없습니다.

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
scripts/setup_layout.sh ~/pdk              # Magic, Netgen과 PDK의 레이아웃 파일 (해시 확인)
export PDK_ROOT=~/pdk/share/pdk MUXTS_MAGIC=~/pdk/magic/bin/magic MUXTS_NETGEN=~/pdk/netgen/bin/netgen
python scripts/check_layout.py configs/array256.yaml              # GDS 생성, DRC, LVS
python scripts/extract_layout.py configs/default.yaml             # 기생 추출
python scripts/extract_layout.py configs/array256.yaml
python sim/postlayout.py out/muxts20/extract out/muxts256/extract
python scripts/draw_layout.py configs/array256.yaml out/muxts256/layout/muxts256.gds out/layout.png
```

`build`는 넷리스트(`.spice`), 주소표(`address_map.csv`), 한계표(`limits.md`)를 만듭니다.

GDS 파일은 이 레포에 두지 않습니다. `scripts/check_layout.py`로 생성합니다.

## 바꾸는 방법

| 하고 싶은 일 | 고칠 곳 |
|---|---|
| 소자 크기, 종류, 배열 크기 변경 | `configs/*.yaml` |
| W와 L 조합을 한 번에 배치 | 유닛에 `sweep: {w: [...], l: [...]}` |
| 같은 소자를 여러 번 배치 | 유닛에 `repeat: n` |
| open 칸 배치 변경 | `array.open_per_column` (기본 true: 열마다 0번 행이 open 칸) |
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
| `characterize.py`, `headroom.py` | 스위치 Ron과 DUT 전류 측정, 헤드룸 판정 |
| `build.py` | 출력 파일과 disclaimer 작성 |
| `layout/` | 코어 GDS. `core.py`가 전체 조립, `switch.py`가 스위치, `logic.py`가 로직 배선, `dut.py`가 소자 배치, `verify.py`가 DRC와 LVS, `wires.py`가 배선 저항 계산 |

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

## 헤드룸과 disclaimer

T-gate의 Ron은 전원 중간 부근에서 가장 커집니다. `headroom.py`는 5개 코너, 3개 온도, VSW ±10% 중 가장 나쁜 Ron으로 유닛마다 필요한 패드 전압을 계산합니다.

- **PASS**: DUT 전 구간에서 force 스위치 강하가 `max_drop` 이내이고 패드가 전원 범위 안에 있습니다.
- 소스 버스 배선 때문에 소스가 움직이는 양도 `max_source_lift`(0.1 V)로 제한합니다.
- 저항은 PDK 전류 밀도 한계(500 µA/µm)도 함께 확인합니다.
- **LIMITED**: 허용 전류와 사용 가능한 전압 범위를 넷리스트 헤더, 주소표, 한계표에 적습니다. 유닛에 `waiver: "사유"`가 없으면 빌드가 실패합니다.

### 항상 적용되는 한계

- sense 루프가 열리면 1.8 V DUT에 과전압이 걸릴 수 있습니다. 슬롯을 켜기 전에 SMU 전압 제한을 설정하세요.
- 꺼진 슬롯들의 누설 합이 최소 측정 전류를 정합니다. 반드시 **같은 열**의 open 슬롯 값을 빼세요. 다른 열의 누설은 열 스위치가 끊으므로 열마다 값이 다릅니다. 수치는 `sim/report.py`가 만드는 `reports/summary.md`에 있습니다.
- 작은 커패시턴스는 버스 기생에 묻힙니다. 같은 열의 open 슬롯 값을 빼세요. 125 °C에서 약 0.5 pF보다 작은 커패시터는 1 MHz로 재세요. 256칸에서 100 kHz로 재면 누설 때문에 오차가 2 %를 넘습니다.
- 주소는 `en`이 low일 때만 바꾸세요. high에서 바꾸면 두 DUT가 동시에 연결됩니다.
- PMOS를 측정할 때 `sfn`은 0 V로 두세요.
- NMOS 바디는 기판에 고정됩니다. `dnw: true`는 바디를 소스에 묶지만 deep n-well 다이오드는 모델링하지 않습니다.
- `guard_ring`은 표시용입니다. 레이아웃은 FET과 저항에 항상 가드링을 그립니다.
- sense 탭은 소자의 금속 1, 2에 붙습니다. PDK 소자 셀 안의 컨택과 local interconnect 저항은 측정값에 남습니다. 칸별 값은 `sim/postlayout.py`가 `reports/data/postlayout.json`에 적습니다.
- open 슬롯을 빼고 1 µA 이상이면 추가 오차는 TT 27 °C, SS 125 °C, FF -40 °C에서 FET 1 %, 저항 0.5 % 이내입니다. SF 125 °C에서는 고저항이 가장 작은 전류에서 0.5 %를 넘습니다. 빼지 않으면 125 °C의 작은 전류는 수십 % 틀릴 수 있습니다.
- 모든 결과는 SPICE 모델 기반입니다. 미스매치와 실리콘 검증은 포함하지 않습니다.
