#!/usr/bin/env python3
"""Build the Windows tools with mingw-w64.

Outputs apm_x86.dll (native APM3 services), aleste_pad.exe (WSL2 gamepad
relay) and launcher.exe.

Usage: python3 build_windows.py [output_dir]   (default: out/windows)
"""

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
KIT = Path(os.environ.get("KIT") or ROOT / "kit")
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "out/windows"

MINGW_GCC = "i686-w64-mingw32-gcc"
MINGW_WINDRES = "i686-w64-mingw32-windres"


def check(command):
    if subprocess.run(command).returncode != 0:
        raise SystemExit(1)


def main():
    work = Path(tempfile.mkdtemp(prefix="senjin-win-"))
    try:
        OUT.mkdir(parents=True, exist_ok=True)
        check([sys.executable, str(KIT / "version/gen_version.py"),
               "--dir", str(ROOT), "--out", str(work)])

        version_rc = (work / "version.rc").read_text(encoding="utf-8")
        # Replace the two properties the DLL reports instead of the launcher's
        # executable name (re.sub keeps the rest byte for byte).
        apm_rc = re.sub(r'"OriginalFilename", "[^"]*"',
                        '"OriginalFilename", "apm_x86.dll"', version_rc)
        apm_rc = re.sub(r'"FileDescription", "[^"]*"',
                        '"FileDescription", "Senjin Aleste - native APM3 services"',
                        apm_rc)
        (work / "apm.rc").write_text(apm_rc, encoding="utf-8")

        check([MINGW_WINDRES, str(work / "apm.rc"), "-I" + str(work),
               "-o", str(work / "res.o")])

        sources = [
            ROOT / "src/apm3/apm3.c",
            ROOT / "src/apm3/video.c",
            ROOT / "src/apm3/d3dstats.c",
            ROOT / "src/apm3/d3dcache.c",
            ROOT / "src/apm3/pause.c",
            KIT / "crt/kit_crt.c",
        ]
        check([MINGW_GCC, "-O2", "-Wall", "-Wno-unused-parameter", "-shared",
               "-s", "-static-libgcc", "-I" + str(work)]
              + [str(source) for source in sources]
              + ["-I" + str(KIT / "crt"),
                 str(ROOT / "src/apm3/apm_x86.def"),
                 str(work / "res.o"),
                 "-o", str(OUT / "apm_x86.dll"),
                 "-Wl,--enable-stdcall-fixup"])
        print("APM_OK %s" % (OUT / "apm_x86.dll"))

        check([MINGW_GCC, "-O2", "-s", "-I" + str(work),
               "-o", str(OUT / "aleste_pad.exe"),
               str(ROOT / "src/pad/aleste_pad.c"), "-lws2_32"])
        print("PAD_OK %s" % (OUT / "aleste_pad.exe"))

        check([sys.executable, str(KIT / "launcher/build.py"),
               str(ROOT), str(OUT)])
        return 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
