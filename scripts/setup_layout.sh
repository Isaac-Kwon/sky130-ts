#!/bin/sh
# Fetch Magic, Netgen and the PDK files the layout needs, all pinned and hash checked.
# usage: scripts/setup_layout.sh DEST
# On Debian or Ubuntu also: apt install tcl8.6 tk8.6 libcairo2
set -eu
dest=${1:?usage: setup_layout.sh DEST}
here=$(cd "$(dirname "$0")" && pwd)
base=https://conda.anaconda.org/litex-hub
mkdir -p "$dest"

fetch() { # url sha256 folder [tar options]
    curl -fL -o "$dest/pkg.tar.bz2" "$1"
    echo "$2  $dest/pkg.tar.bz2" | sha256sum -c -
    out=$3; shift 3
    mkdir -p "$out"
    tar xjf "$dest/pkg.tar.bz2" -C "$out" "$@"
    rm "$dest/pkg.tar.bz2"
}

fetch $base/linux-64/magic-8.3.465_0_g5477395-20240223_100318.tar.bz2 \
    3704f63b553604cd85c4b6ee508276489033e0103c132883335b792ccffa7089 "$dest/magic"
fetch $base/linux-64/netgen-1.5.272_0_g178af5f-20240223_100318.tar.bz2 \
    951953df3ef546d3d90b37b7f2e420af922f0d32bd3ad420008728897ffa7646 "$dest/netgen"
# The packages hold a placeholder path that conda would normally replace.
python3 -I "$here/relocate.py" "$dest/magic"
python3 -I "$here/relocate.py" "$dest/netgen"
[ "${TOOLS_ONLY:-}" ] && exit 0
fetch $base/noarch/open_pdks.sky130a-1.0.471_0_g97d0844-20240223_100318.tar.bz2 \
    37736ab56036733eaaff5f8f77a42c98caf75c82bc6b5dae59a727d24eabdd83 "$dest" \
    --wildcards '*/libs.tech/magic/*' '*/libs.tech/netgen/*' '*/libs.tech/klayout/*' '*/sky130_fd_pr/mag/*'
