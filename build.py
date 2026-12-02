#!/usr/bin/env python3
"""Senjin Aleste - native Linux port: one-step build.

Usage: python3 build.py /path/to/senxin_aleste_apm3.exe

  1. translates your executable into C (recomp/gen) - needs python3 + capstone + pefile
  2. compiles it with the native layer into out/senjin_aleste - needs gcc, SDL2,
     OpenGL, FreeType, fontconfig

Windows tools (apm_x86.dll, launcher.exe, aleste_pad.exe): run build_windows.py
(mingw-w64).
"""

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def fail(message):
    print(message, file=sys.stderr)
    raise SystemExit(1)


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__.strip())
        return 1 if not argv else 0
    exe = argv[0]

    try:
        import capstone  # noqa: F401
        import pefile    # noqa: F401
    except ImportError:
        fail("missing Python modules: pip install capstone pefile")

    for tool in ("gcc", "sdl2-config", "pkg-config"):
        if not shutil.which(tool):
            fail("missing: %s (Debian/Ubuntu: sudo apt install build-essential "
                 "libsdl2-dev libfreetype-dev libfontconfig-dev libgl-dev "
                 "pkg-config)" % tool)

    if subprocess.run([sys.executable, str(ROOT / "recomp/gen.py"), exe]).returncode:
        return 1
    if subprocess.run([sys.executable, str(ROOT / "build_native.py")]).returncode:
        return 1

    print("Done: out/senjin_aleste - run it with "
          "./play.py /path/to/game/folder")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
