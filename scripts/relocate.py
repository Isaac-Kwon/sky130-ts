"""Point an unpacked conda package at its real location, as conda itself would.
usage: python relocate.py PACKAGE_DIR"""
import re
import sys
from pathlib import Path

root = Path(sys.argv[1]).resolve()
pattern = re.compile(rb"/root/conda-eda/[^\0\s\"':;]*?_h_env[_a-z]*")
for f in root.rglob("*"):
    if f.is_symlink() or not f.is_file() or "info" in f.relative_to(root).parts[:1]:
        continue
    data = f.read_bytes()
    found = max(pattern.findall(data), key=len, default=None)
    if found is None:
        continue
    new = str(root).encode()
    if b"\0" in data:  # keep offsets: pad each string with zero bytes
        data = re.sub(re.escape(found) + rb"([^\0]*)\0",
                      lambda m: new + m[1] + b"\0" * (len(m[0]) - len(new) - len(m[1])), data)
    else:
        data = data.replace(found, new)
    f.write_bytes(data)
    print("relocated", f.relative_to(root))
