#!/bin/sh
# Fetch the pinned SKY130 model files (open_pdks 1.0.471) and check their hash.
# usage: scripts/setup_pdk.sh DEST      needs about 1.5 GB free, 5 to 10 minutes
set -eu
dest=${1:?usage: setup_pdk.sh DEST}
pkg=open_pdks.sky130a-1.0.471_0_g97d0844-20240223_100318.tar.bz2
sha=37736ab56036733eaaff5f8f77a42c98caf75c82bc6b5dae59a727d24eabdd83
mkdir -p "$dest"
curl -fL -o "$dest/$pkg" "https://conda.anaconda.org/litex-hub/noarch/$pkg"
echo "$sha  $dest/$pkg" | sha256sum -c -
tar xjf "$dest/$pkg" -C "$dest" --wildcards \
    '*/sky130_fd_pr/spice/*' '*/libs.tech/ngspice/*' '*/.config/nodeinfo.json'
rm "$dest/$pkg"
echo "export SKY130_NGSPICE=$dest/share/pdk/sky130A/libs.tech/ngspice"
