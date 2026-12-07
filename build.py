#!/usr/bin/env python3
"""Senjin Aleste: único script de build (Flatpak).

Uso, desde la raíz del repositorio:

    python3 build.py [--debug] [ruta/al/dump.zip | carpeta/del/dump]

Construye e instala la app `io.github.senjinaleste.Recomp` con flatpak-builder
desde `io.github.senjinaleste.Recomp.yml`, usando el código del repositorio y
tu volcado del juego.  Sin ruta, busca el volcado en Descargas y Documentos.
`--debug` instala también el runtime .Debug (solo para gdb).

Orden de herramientas: si `flatpak-builder` está instalado se usa ese binario
del sistema; si no, se entra en un contenedor Toolbx (creándolo si hace
falta) e instala allí; si tampoco hay Toolbx, el script no toca el host: explica
cómo instalar flatpak-builder nativamente o con Distrobox.

La app es 100 % Wayland y se ejecuta sin red (`--unshare=network` en el
manifest): no hay lanzador nativo ni script de juego separado.  Se lanza desde
el .desktop o con `flatpak run io.github.senjinaleste.Recomp`.

Los runtimes Freedesktop se instalan siempre desde el remote `flathub` del
**sistema**.  Si el remote está deshabilitado (o no existe), se usa `pkexec`
para habilitarlo/anadirlo: GNOME muestra el diálogo para la contraseña de
administrador.

Uso interno (lo llama el manifest dentro del SDK):

    python3 build.py --native data/senxin_aleste_apm3.exe

Genera el C recompilado y compila `out/senjin_aleste`.
"""

import glob
import hashlib
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SELF = Path(__file__).resolve()

APP_ID = "io.github.senjinaleste.Recomp"
DEBUG_ID = APP_ID + ".Debug"
LOCAL_REMOTE = "senjin-local"
MANIFEST = APP_ID + ".yml"
FLATHUB = "flathub"

RUNTIME_REF = "org.freedesktop.Platform//26.08"
SDK_REF = "org.freedesktop.Sdk//26.08"
REMOTE_URL = "https://flathub.org/repo/flathub.flatpakrepo"

WHEELS = "flatpak/wheels"
CAPSTONE = "capstone-5.0.9-py3-none-manylinux_2_17_x86_64.manylinux2014_x86_64.whl"
PEFILE = "pefile-2024.8.26-py3-none-any.whl"
CAPSTONE_SHA256 = "273fd8d747d2e35c88f91450be51a603ecfaafb00d96d9f315dcb8689c86193e"
PEFILE_SHA256 = "76f8b485dcd3b1bb8166f1128d395fa3d87af26360c2358fb75b80019b957c6f"
CAPSTONE_URL = ("https://files.pythonhosted.org/packages/d1/39/"
                "17747862222bb062e86b501f1f148d5ff589b77908b080d30f7f085cbfb7/" + CAPSTONE)
PEFILE_URL = ("https://files.pythonhosted.org/packages/54/16/"
              "12b82f791c7f50ddec566873d5bdd245baa1491bac11d15ffb98aecc8f8b/" + PEFILE)


def fail(message):
    print(message, file=sys.stderr)
    raise SystemExit(1)


def output(command):
    """Return a command's stdout, or "" when it fails."""
    try:
        proc = subprocess.run(command, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, text=True)
    except OSError:
        return ""
    return proc.stdout if proc.returncode == 0 else ""


# --------------------------------------------------------------------------
# Internal compile step, run by the Flatpak manifest inside the SDK
# --------------------------------------------------------------------------

def compile_native(exe):
    """Generate the C from `exe` and build out/senjin_aleste (old build.py +
    build_native.py, now merged)."""
    if not exe:
        fail("build.py --native needs the path to senxin_aleste_apm3.exe")
    try:
        import capstone  # noqa: F401
        import pefile    # noqa: F401
    except ImportError:
        fail("missing Python modules: pip install capstone pefile")

    for tool in ("gcc", "sdl2-config", "pkg-config"):
        if not shutil.which(tool):
            fail("missing: %s" % tool)

    if subprocess.run([sys.executable, str(ROOT / "recomp/gen.py"), exe]).returncode:
        return 1

    BUILD = ROOT / "recomp/build"
    OUT = ROOT / "out"
    KIT = ROOT / "kit"
    BUILD.mkdir(parents=True, exist_ok=True)
    OUT.mkdir(parents=True, exist_ok=True)

    def checked(command):
        return subprocess.run(command).returncode == 0

    def command_output(command):
        try:
            proc = subprocess.run(command, stdout=subprocess.PIPE, text=True,
                                  check=True)
        except (OSError, subprocess.CalledProcessError):
            fail("cannot run %s" % " ".join(command))
        return proc.stdout.split()

    if not checked([sys.executable, str(KIT / "version/gen_version.py"),
                    "--dir", str(ROOT), "--out", str(BUILD)]):
        return 1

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
        return subprocess.run(["gcc"] + cflags + ["-c", str(source), "-o", str(obj)]).returncode

    with ThreadPoolExecutor(max_workers=2) as pool:
        for code in pool.map(compile_source, pending):
            if code != 0:
                return 1

    for command in (
        ["gcc"] + cflags + ["-g", "-c", str(KIT / "recomp_x86/x86rt.c"),
                            "-o", str(BUILD / "x86rt.o")],
    ):
        if not checked(command):
            return 1
    for source in sorted((ROOT / "native").glob("*.c")):
        if not checked(["gcc"] + cflags + ["-g", "-c", str(source),
                                           "-o", str(BUILD / ("n_" + source.stem + ".o"))]):
            return 1

    for obj in sorted(BUILD.glob("rc_*.o")):
        if not (ROOT / "recomp/gen" / (obj.stem + ".c")).exists():
            obj.unlink()

    binary = OUT / "senjin_aleste"
    objects = (sorted(BUILD.glob("rc_*.o"))
               + [BUILD / "x86rt.o"]
               + sorted(BUILD.glob("n_*.o")))
    if not checked(["gcc", "-o", str(binary)] + [str(obj) for obj in objects]
                   + ["-lm", "-lpthread"]
                   + command_output(["sdl2-config", "--libs"])
                   + command_output(["pkg-config", "--libs", "freetype2", "fontconfig"])
                   + ["-lGL"]):
        return 1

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


# --------------------------------------------------------------------------
# Flatpak tooling
# --------------------------------------------------------------------------

def in_toolbox():
    return (os.environ.get("SENJIN_IN_TOOLBOX") == "1"
            or Path("/run/.toolboxenv").exists())


def in_container():
    return (Path("/run/.containerenv").exists()
            or Path("/.dockerenv").exists())


def toolbox_has_container(name):
    for line in output(["toolbox", "list", "--containers"]).splitlines():
        fields = line.split()
        if len(fields) >= 2 and fields[1] == name:
            return True
    return False


def system_name():
    name = "your distribution"
    try:
        for line in Path("/etc/os-release").read_text(encoding="utf-8").splitlines():
            if line.startswith("PRETTY_NAME="):
                name = line.split("=", 1)[1].strip().strip('"')
                break
            if line.startswith("NAME=") and name == "your distribution":
                name = line.split("=", 1)[1].strip().strip('"')
                break
    except OSError:
        pass
    return name


def install_command(packages):
    """The local package manager command that installs `packages`, or ""."""
    managers = (
        ("rpm-ostree", "sudo rpm-ostree install %s"),
        ("apt", "sudo apt install %s"),
        ("apt-get", "sudo apt-get install %s"),
        ("dnf", "sudo dnf install %s"),
        ("pacman", "sudo pacman -S %s"),
        ("zypper", "sudo zypper install %s"),
        ("apk", "sudo apk add %s"),
        ("xbps-install", "sudo xbps-install %s"),
    )
    for tool, template in managers:
        if shutil.which(tool):
            return template % packages
    return ""


def print_install_hint():
    """Neither flatpak-builder nor Toolbx is available (Debian, Arch, Alpine,
    plain Fedora, ...): do not touch the host, just explain the two ways to get
    flatpak-builder, natively or with a Distrobox container."""
    name = system_name()
    print("  Detected: %s" % name, file=sys.stderr)
    print("", file=sys.stderr)
    print("  Option 1 - install flatpak-builder natively:", file=sys.stderr)
    command = install_command("flatpak flatpak-builder")
    if command:
        print("    %s" % command, file=sys.stderr)
    else:
        print("    install the packages 'flatpak' and 'flatpak-builder' with the",
              file=sys.stderr)
        print("    package manager of %s." % name, file=sys.stderr)
    print("", file=sys.stderr)
    print("  Option 2 - install Distrobox and build inside a container:",
          file=sys.stderr)
    command = install_command("distrobox")
    if command:
        print("    %s" % command, file=sys.stderr)
    else:
        print("    install distrobox (https://distrobox.it) with your package",
              file=sys.stderr)
        print("    manager.", file=sys.stderr)
    print("    distrobox create --name senjin-recomp "
          "--image quay.io/toolbx/ubuntu-toolbox:24.04", file=sys.stderr)
    print("    distrobox enter senjin-recomp -- "
          "sudo apt install flatpak flatpak-builder", file=sys.stderr)
    print("    # inside that container, from this repository:",
          file=sys.stderr)
    print("    python3 build.py", file=sys.stderr)
    print("  Then run this script again.", file=sys.stderr)


def run_as_root(command):
    """Run a command as root inside the toolbox (Toolbx gives passwordless
    sudo).  `sudo -n` prints "a password is required" when it cannot use the
    cached credentials; that is expected inside the toolbox."""
    if os.geteuid() == 0:
        return subprocess.run(command)
    probe = subprocess.run(["sudo", "-n", "true"], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL)
    if probe.returncode == 0:
        return subprocess.run(["sudo"] + command)
    return subprocess.run(["sudo", "-S"] + command, input=b"\n")


def update_toolbox_packages():
    if (os.environ.get("SENJIN_NO_UPDATE") == "1"
            or os.environ.get("SENJIN_NO_DNF_UPDATE") == "1"):
        return
    if not in_toolbox() or not shutil.which("dnf"):
        return
    print("Updating the toolbox packages with dnf (SENJIN_NO_UPDATE=1 skips this)...")
    if run_as_root(["dnf", "upgrade", "--refresh", "-y"]).returncode != 0:
        print("warning: dnf upgrade failed; continuing with the installed packages.",
              file=sys.stderr)


def install_flatpak_packages():
    return run_as_root(["dnf", "install", "-y", "flatpak", "flatpak-builder"])


def flatpak_ref_installed(ref, scope=None):
    command = ["flatpak", "info"]
    if scope:
        command.append(scope)
    command.append(ref)
    return subprocess.run(command, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL).returncode == 0


def flatpak_has_remote(scope, name):
    """Check a remote, including disabled ones."""
    # `flatpak remotes` hides disabled remotes unless --show-disabled is given,
    # and senjin-local is disabled between builds; without it, a second run
    # would not find the remote and `remote-add` would fail with "already
    # exists".  Older flatpak has no --show-disabled, so fall back.
    for extra in (["--show-disabled"], []):
        try:
            proc = subprocess.run(
                ["flatpak", "remotes", scope] + extra + ["--columns=name"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        except OSError:
            continue
        if proc.returncode == 0:
            return name in proc.stdout.splitlines()
    return False


def flathub_system_state():
    """'enabled', 'disabled' or 'missing' for the system flathub remote."""
    proc = subprocess.run(
        ["flatpak", "remotes", "--system", "--show-disabled",
         "--columns=name,options"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    if proc.returncode != 0:
        # Older flatpak: no options column; any listed remote is enabled.
        return "enabled" if flatpak_has_remote("--system", FLATHUB) else "missing"
    for line in proc.stdout.splitlines():
        fields = line.split("\t")
        if fields and fields[0] == FLATHUB:
            options = fields[1].split(",") if len(fields) > 1 else []
            return "disabled" if "disabled" in options else "enabled"
    return "missing"


def on_host(args):
    """Run a command on the real host when inside Toolbx, so polkit shows
    GNOME's password dialog instead of trying to use the container's agent."""
    if in_toolbox() and shutil.which("flatpak-spawn"):
        return ["flatpak-spawn", "--host"] + args
    return args


def ensure_flathub_system():
    """Make the flathub system remote usable.  pkexec triggers GNOME's polkit
    agent, so the user is asked for the administrator password."""
    state = flathub_system_state()
    if state == "enabled":
        return True
    if not shutil.which("pkexec"):
        print("error: pkexec is not available; cannot change the system flathub "
              "remote.", file=sys.stderr)
        return False
    if state == "disabled":
        print("Enabling the system flathub remote (administrator password "
              "requested by GNOME)...")
        command = ["flatpak", "remote-modify", "--system", "--enable", FLATHUB]
    else:
        print("Adding the system flathub remote (administrator password "
              "requested by GNOME)...")
        command = ["flatpak", "remote-add", "--system", "--if-not-exists",
                   FLATHUB, REMOTE_URL]
    if subprocess.run(on_host(["pkexec"] + command)).returncode != 0:
        print("error: could not change the system flathub remote.", file=sys.stderr)
        return False
    if flathub_system_state() != "enabled":
        print("error: the system flathub remote is still not enabled.", file=sys.stderr)
        return False
    return True


def install_flatpak_ref(ref):
    """Always prefer the system flathub remote for runtimes and SDKs."""
    if flatpak_ref_installed(ref):
        return True
    if not ensure_flathub_system():
        return False
    print("Installing %s from flathub (system)..." % ref)
    subprocess.run(["flatpak", "install", "-y", "--system", FLATHUB, ref])
    if flatpak_ref_installed(ref):
        return True
    print("error: could not install %s from the system flathub remote."
          % ref, file=sys.stderr)
    return False


def update_flatpak_ref(ref):
    """Refresh a runtime that is already installed (system first).  A failure
    is only a warning: a build still works with the installed version."""
    if (os.environ.get("SENJIN_NO_UPDATE") == "1"
            or os.environ.get("SENJIN_NO_FLATPAK_UPDATE") == "1"):
        return
    for scope in ("--system", "--user"):
        if not flatpak_ref_installed(ref, scope):
            continue
        print("Updating %s (%s)..." % (ref, scope[2:]))
        if subprocess.run(["flatpak", "update", "-y", "--noninteractive",
                           scope, ref]).returncode != 0:
            print("warning: could not update %s (%s); using the installed version."
                  % (ref, scope[2:]), file=sys.stderr)


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def check_sha256(path, expected):
    try:
        return sha256_file(path) == expected
    except OSError:
        return False


def fetch_wheel(url, destination, expected):
    destination = Path(destination)
    if check_sha256(destination, expected):
        return
    for suffix in ("", ".part"):
        try:
            (destination.parent / (destination.name + suffix)).unlink()
        except FileNotFoundError:
            pass
    print("Downloading %s..." % destination.name)
    partial = destination.with_name(destination.name + ".part")
    last_error = None
    for attempt in range(3):
        try:
            request = urllib.request.Request(
                url, headers={"User-Agent": "senjin-recomp-build"})
            with urllib.request.urlopen(request, timeout=60) as response, \
                    open(partial, "wb") as stream:
                shutil.copyfileobj(response, stream, 1 << 20)
            os.replace(partial, destination)
            break
        except (OSError, urllib.error.URLError) as exc:
            last_error = exc
            try:
                partial.unlink()
            except FileNotFoundError:
                pass
            if attempt < 2:
                time.sleep(2)
    else:
        print("error: could not download %s: %s" % (destination.name, last_error),
              file=sys.stderr)
        raise SystemExit(1)
    if not check_sha256(destination, expected):
        print("error: wrong sha256 for %s" % destination, file=sys.stderr)
        raise SystemExit(1)


def main(argv):
    if any(arg in ("-h", "--help") for arg in argv):
        print(__doc__.strip())
        return 0

    # The manifest calls this script to compile the game inside the SDK.
    if argv and argv[0] == "--native":
        return compile_native(argv[1] if len(argv) > 1 else "")

    # --debug also installs the debug runtime (only useful with gdb).
    # Join the remaining words so paths with spaces work without quotes.
    with_debug = False
    words = []
    remaining = list(argv)
    while remaining:
        arg = remaining.pop(0)
        if arg == "--debug":
            with_debug = True
        elif arg == "--":
            words.extend(remaining)
            remaining = []
        else:
            words.append(arg)
    game_input = " ".join(words)

    # Tool order: a flatpak-builder already on the system wins.  Otherwise use
    # Toolbx, creating the container and installing flatpak-builder inside it.
    # With neither available, stop and explain the two ways to install it.
    builder = shutil.which("flatpak-builder")
    if not builder and not in_toolbox() and not in_container():
        if not shutil.which("toolbox"):
            print("error: flatpak-builder is not installed and Toolbx is not "
                  "available.", file=sys.stderr)
            print_install_hint()
            return 1
        name = os.environ.get("SENJIN_TOOLBOX", "senjin-recomp")
        if not toolbox_has_container(name):
            print("Creating the toolbox container %s..." % name)
            subprocess.run(["toolbox", "--assumeyes", "create", "--container", name],
                           check=True)
        print("Entering the toolbox container %s..." % name)
        os.environ["SENJIN_IN_TOOLBOX"] = "1"
        os.execvp("toolbox", ["toolbox", "run", "--container", name, "--",
                              "env", "SENJIN_IN_TOOLBOX=1",
                              sys.executable, str(SELF)] + list(argv))

    os.chdir(ROOT)
    update_toolbox_packages()

    if not shutil.which("flatpak") or not builder:
        if (in_toolbox() or in_container()) and shutil.which("dnf"):
            print("Installing flatpak and flatpak-builder in the container...")
            if install_flatpak_packages().returncode != 0:
                fail("could not install flatpak/flatpak-builder automatically.")
        builder = shutil.which("flatpak-builder")
        if not shutil.which("flatpak") or not builder:
            print("error: flatpak and flatpak-builder are required.",
                  file=sys.stderr)
            print_install_hint()
            return 1

    # The user's game data, under the generic name the manifest expects.
    find_game = [sys.executable, "tools/find_game.py",
                 "--sha256-file", str(ROOT / "recomp/exe.sha256"),
                 "--output", str(ROOT / "game.zip")]
    if game_input:
        find_game += ["--input", game_input]
    if subprocess.run(find_game).returncode != 0:
        return 1

    # Runtimes from the system flathub remote.
    if not install_flatpak_ref(RUNTIME_REF):
        return 1
    if not install_flatpak_ref(SDK_REF):
        return 1
    update_flatpak_ref(RUNTIME_REF)
    update_flatpak_ref(SDK_REF)

    # Build dependencies: fetch the exact wheels once; the build sandbox has
    # no network (--no-network below).
    wheels = Path(WHEELS)
    wheels.mkdir(parents=True, exist_ok=True)
    fetch_wheel(CAPSTONE_URL, wheels / CAPSTONE, CAPSTONE_SHA256)
    fetch_wheel(PEFILE_URL, wheels / PEFILE, PEFILE_SHA256)

    # Export into the persistent repo/ directory and install from one stable
    # local remote, "senjin-local", left disabled: a local app has nothing to
    # fetch with `flatpak update`, and a disabled remote cannot fail later.
    def origin_of(ref):
        try:
            proc = subprocess.run(["flatpak", "info", "--user", "--show-origin", ref],
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  text=True)
        except OSError:
            return ""
        return proc.stdout.strip() if proc.returncode == 0 else ""

    stale_origins = []
    for ref in output(["flatpak", "list", "--user", "--all", "--columns=ref"]).split():
        if not (ref.startswith("app/" + APP_ID + "/")
                or ref.startswith(APP_ID + "/")
                or ref.startswith("runtime/" + DEBUG_ID + "/")
                or ref.startswith(DEBUG_ID + "/")):
            continue
        origin = origin_of(ref)
        if origin in ("", "-", LOCAL_REMOTE) or not origin.endswith("-origin"):
            continue
        if origin not in stale_origins:
            stale_origins.append(origin)

    print("Building %s (this takes a few minutes)..." % APP_ID)
    build = subprocess.run([
        builder, "--user", "--force-clean", "--disable-rofiles-fuse",
        "--repo=" + str(ROOT / "repo"), "build-dir", MANIFEST,
    ])
    if build.returncode != 0:
        return 1

    repo_uri = (ROOT / "repo").as_uri()
    if flatpak_has_remote("--user", LOCAL_REMOTE):
        subprocess.run([
            "flatpak", "remote-modify", "--user", "--no-gpg-verify",
            "--no-use-for-deps", "--enumerate", "--enable",
            "--url=" + repo_uri, LOCAL_REMOTE,
        ], check=True)
    else:
        subprocess.run([
            "flatpak", "remote-add", "--user", "--no-gpg-verify",
            "--no-use-for-deps", LOCAL_REMOTE, repo_uri,
        ], check=True)

    refs = []
    for ref in output(["flatpak", "remote-ls", "--user", "--all",
                       "--columns=ref", LOCAL_REMOTE]).splitlines():
        if ref.startswith("app/" + APP_ID + "/"):
            refs.append(ref)
        elif ref.startswith(APP_ID + "/"):
            refs.append("app/" + ref)
        elif ref.startswith("runtime/" + DEBUG_ID + "/"):
            if with_debug:
                refs.append(ref)
        elif ref.startswith(DEBUG_ID + "/"):
            if with_debug:
                refs.append("runtime/" + ref)

    if not refs:
        for pattern in (
            str(ROOT / "repo/refs/heads/app" / APP_ID / "*" / "*"),
        ) + ((str(ROOT / "repo/refs/heads/runtime" / DEBUG_ID / "*" / "*"),)
              if with_debug else ()):
            for path in sorted(glob.glob(pattern)):
                if os.path.isfile(path):
                    refs.append(os.path.relpath(
                        path, str(ROOT / "repo/refs/heads")))

    if not refs:
        fail("%s (%s) does not provide %s" % (LOCAL_REMOTE, repo_uri, APP_ID))

    subprocess.run(["flatpak", "install", "--user", "--reinstall",
                    "--noninteractive", LOCAL_REMOTE] + refs, check=True)

    if not with_debug:
        for ref in output(["flatpak", "list", "--user", "--all",
                           "--columns=ref"]).split():
            if not (ref.startswith("runtime/" + DEBUG_ID + "/")
                    or ref.startswith(DEBUG_ID + "/")):
                continue
            print("Removing the debug runtime %s (use --debug to keep it)..." % ref)
            subprocess.run(["flatpak", "uninstall", "--user", "-y",
                            "--noninteractive", ref],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    if subprocess.run(["flatpak", "remote-modify", "--user", "--disable",
                       LOCAL_REMOTE]).returncode != 0:
        print("warning: could not disable the %s remote" % LOCAL_REMOTE,
              file=sys.stderr)

    for remote in stale_origins:
        if not flatpak_has_remote("--user", remote):
            continue
        if remote in output(["flatpak", "list", "--user", "--all",
                             "--columns=origin"]).splitlines():
            print("warning: %s is still the origin of an installed ref; keeping it"
                  % remote, file=sys.stderr)
            continue
        print("Removing the old Flatpak remote %s..." % remote)
        if subprocess.run(["flatpak", "remote-delete", "--user", "--force",
                           "--noninteractive", remote],
                          stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL).returncode != 0:
            print("warning: could not remove the Flatpak remote %s" % remote,
                  file=sys.stderr)

    print("Installed %s. Run it with: flatpak run %s" % (APP_ID, APP_ID))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
