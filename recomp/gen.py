#!/usr/bin/env python3
"""Senjin Aleste: translates YOUR copy of the game executable into C.

Usage: python3 recomp/gen.py /path/to/senxin_aleste_apm3.exe

The generator is kit/recomp_x86 (see its README).  The generated C contains
the game's code: it stays on your machine (recomp/gen, ignored by git).
Never publish it.
"""

import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KIT = Path(os.environ.get("KIT") or ROOT / "kit")


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main(argv):
    exe = argv[0] if argv else os.environ.get("EXE", "")
    if not exe or not Path(exe).is_file():
        print("usage: python3 recomp/gen.py /path/to/senxin_aleste_apm3.exe",
              file=sys.stderr)
        return 1
    exe = Path(exe)

    expected = (ROOT / "recomp/exe.sha256").read_text(encoding="utf-8").split()[0]
    found = sha256_file(exe)
    if expected != found and os.environ.get("FORCE") != "1":
        print("This executable is not the supported version "
              "(Senjin Aleste APM3, VER 1.02).", file=sys.stderr)
        print("  expected: %s" % expected, file=sys.stderr)
        print("  found:    %s" % found, file=sys.stderr)
        print("Set FORCE=1 to try anyway (unsupported).", file=sys.stderr)
        return 1

    output = ROOT / "recomp/gen"
    output.mkdir(parents=True, exist_ok=True)
    for stale in output.glob("rc_*.c"):
        stale.unlink()

    code = subprocess.run([sys.executable, str(KIT / "recomp_x86/x86recomp.py"),
                           str(exe), str(ROOT / "recomp/recomp_info.json"),
                           "--out", str(output)]).returncode
    if code != 0:
        return 1
    shutil.copy2(KIT / "recomp_x86/x86rt.h", output / "x86rt.h")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
