#!/usr/bin/env python3
"""Senjin Aleste: builds the native port (Linux 64-bit) from the generated C.

Usage: python3 build_native.py [output_dir]

Normally called by build.py, which first generates the C from your exe.
The generated C (recomp/gen) is compiled once (cached .o files); the native
layer is rebuilt every time.
"""

import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent
KIT = Path(os.environ.get("KIT") or ROOT / "kit")
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "out"
BUILD = ROOT / "recomp/build"

GCC = "gcc"


def check(command):
    if subprocess.run(command).returncode != 0:
        raise SystemExit(1)


def command_output(command):
    try:
        proc = subprocess.run(command, stdout=subprocess.PIPE, text=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        raise SystemExit("cannot run %s" % " ".join(command))
    return proc.stdout.split()


def main():
    BUILD.mkdir(parents=True, exist_ok=True)
    OUT.mkdir(parents=True, exist_ok=True)

    check([sys.executable, str(KIT / "version/gen_version.py"),
           "--dir", str(ROOT), "--out", str(BUILD)])

    cflags = (["-O1", "-w", "-fno-strict-aliasing"]
              + command_output(["sdl2-config", "--cflags"])
              + command_output(["pkg-config", "--cflags", "freetype2", "fontconfig"])
              + ["-I" + str(ROOT / "recomp/gen"),
                 "-I" + str(KIT / "recomp_x86"),
                 "-I" + str(ROOT / "native"),
                 "-I" + str(BUILD)])

    generated = sorted((ROOT / "recomp/gen").glob("rc_*.c"))
    pending = []
    for source in generated:
        obj = BUILD / (source.stem + ".o")
        if obj.exists() and obj.stat().st_mtime > source.stat().st_mtime:
            continue
        pending.append((source, obj))

    def compile_source(job):
        source, obj = job
        return subprocess.run([GCC] + cflags + ["-c", str(source), "-o", str(obj)]).returncode

    with ThreadPoolExecutor(max_workers=2) as pool:
        for code in pool.map(compile_source, pending):
            if code != 0:
                raise SystemExit(1)

    check([GCC] + cflags + ["-g", "-c", str(KIT / "recomp_x86/x86rt.c"),
                            "-o", str(BUILD / "x86rt.o")])
    for source in sorted((ROOT / "native").glob("*.c")):
        check([GCC] + cflags + ["-g", "-c", str(source),
                                "-o", str(BUILD / ("n_" + source.stem + ".o"))])

    for obj in sorted(BUILD.glob("rc_*.o")):
        if not (ROOT / "recomp/gen" / (obj.stem + ".c")).exists():
            obj.unlink()

    binary = OUT / "senjin_aleste"
    objects = (sorted(BUILD.glob("rc_*.o"))
               + [BUILD / "x86rt.o"]
               + sorted(BUILD.glob("n_*.o")))
    check([GCC, "-o", str(binary)] + [str(obj) for obj in objects]
          + ["-lm", "-lpthread"]
          + command_output(["sdl2-config", "--libs"])
          + command_output(["pkg-config", "--libs", "freetype2", "fontconfig"])
          + ["-lGL"])

    # The native layer must not export names a system library could bind to
    # (#7: GLib's g_free on Wayland).
    try:
        exported = subprocess.run(["nm", "-D", "--defined-only", str(binary)],
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  text=True).stdout
    except OSError:
        exported = ""
    names = []
    for line in exported.splitlines():
        fields = line.split()
        if (len(fields) >= 3 and fields[1] in ("T", "D", "B")
                and not re.match(r"^(_|(environ|stderr|stdout|stdin|main)(@|$))",
                                 fields[2])):
            names.append(fields[2])
    if names:
        print("warning: symbols exported by %s: %s" % (binary, " ".join(names)))

    print("NATIF_OK %s" % binary)
    return 0


if __name__ == "__main__":
    sys.exit(main())
