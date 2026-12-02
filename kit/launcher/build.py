#!/usr/bin/env python3
"""Build the common launcher for a project (mingw cross-compilation).

Usage: python3 build.py <project_dir> [output_dir]
       (default output: <project>/release)

The project dir holds VERSION, project.ini, launcher.ini and, optionally,
icon.ico.  NB: -D__USE_MINGW_ANSI_STDIO=0 is required (kit_launcher.c relies
on MS SWprintf semantics: %s = wide, %S = narrow).
"""

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

KIT = Path(__file__).resolve().parents[1]
MINGW_GCC = "x86_64-w64-mingw32-gcc"
MINGW_WINDRES = "x86_64-w64-mingw32-windres"


def check(command):
    if subprocess.run(command).returncode != 0:
        raise SystemExit(1)


def main(argv):
    if not argv:
        print("usage: python3 kit/launcher/build.py <project_dir> [output_dir]",
              file=sys.stderr)
        return 1
    project = Path(argv[0]).resolve()
    out = Path(argv[1]).resolve() if len(argv) > 1 else project / "release"
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="senjin-launcher-"))
    try:
        check([sys.executable, str(KIT / "version/gen_version.py"),
               "--dir", str(project), "--out", str(work)])

        lines = ['1 24 "%s"' % (KIT / "launcher/launcher.manifest")]
        icon = project / "icon.ico"
        if icon.is_file():
            lines.append('2 ICON "%s"' % icon)
        lines.append('#include "version.rc"')
        (work / "launcher.rc").write_text("\n".join(lines) + "\n", encoding="utf-8")

        check([MINGW_WINDRES, str(work / "launcher.rc"), "-I" + str(work),
               "-o", str(work / "res.o")])
        check([MINGW_GCC, "-O2", "-w", "-mwindows", "-municode",
               "-D__USE_MINGW_ANSI_STDIO=0", "-I" + str(work),
               str(KIT / "launcher/kit_launcher.c"),
               str(KIT / "launcher/kit_extract.c"),
               "-I" + str(KIT / "launcher"),
               str(work / "res.o"),
               "-o", str(out / "launcher.exe"),
               "-lcomctl32", "-lshell32", "-lole32", "-lole32",
               "-luser32", "-lgdi32"])
        print("LAUNCHER_OK %s" % (out / "launcher.exe"))

        # The launcher reads launcher.ini next to itself; never overwritten
        # (user settings).
        target = out / "launcher.ini"
        if not target.exists() and (project / "launcher.ini").is_file():
            shutil.copy2(project / "launcher.ini", target)

        # The game includes the same version.h.
        version_h = work / "version.h"
        if version_h.is_file():
            shutil.copy2(version_h, project / "version.h")
        return 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
