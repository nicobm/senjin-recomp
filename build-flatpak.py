#!/usr/bin/env python3
"""Build and install the Flatpak locally.

Run this from the repository root.  On Fedora Atomic (Silverblue, Bazzite)
the script re-executes itself inside the toolbox container "senjin-recomp",
creating it (and downloading the Fedora toolbox image after answering yes
automatically) if needed; inside, it installs flatpak-builder with dnf when
missing.  On every run it also updates the toolbox packages (dnf upgrade)
and the Freedesktop runtime/SDK (flatpak update); set SENJIN_NO_UPDATE=1 to
skip both, or SENJIN_NO_DNF_UPDATE=1 / SENJIN_NO_FLATPAK_UPDATE=1 to skip
one of them.  Set SENJIN_TOOLBOX to use another container name, or run the
script inside `toolbox enter` yourself.  Without toolbox (Debian, Arch,
Alpine, plain Fedora, ...) it does not touch the host: it prints the install
command for the detected package manager and exits.

    python3 build-flatpak.py [--debug] "/path/to/your/game/dump.zip"
    python3 build-flatpak.py [--debug] /path/to/dump.rar
    python3 build-flatpak.py [--debug]

With no path it searches the XDG Downloads and Documents folders.  The dump
may be a .zip, .rar, .7z or an extracted folder: the script looks inside it
for senxin_aleste_apm3.exe, checks its SHA-256 against recomp/exe.sha256 and
writes a normalized game.zip for the manifest.  Words of a path are joined
again with spaces, so a dump name with spaces can be passed unquoted; the
shell metacharacters of a name ((, ), [, ]) are not interpreted by Python.

--debug also installs the <app-id>.Debug runtime (the debug symbols that
flatpak-builder splits out of the build); it is only useful with gdb and is
not needed to play, so it is not installed by default.

The manifest uses this directory as its source tree and a generic game.zip
for the game data: the repository never hardcodes the name of a particular
dump, and no source snapshot is needed.  tools/find_game.py does the
searching, hash check and zip normalization.  The Freedesktop Platform and
SDK 26.08 are installed automatically if they are missing, and the Python build
dependencies are downloaded into flatpak/wheels/ on the first run; the
Flatpak build itself has no network access.

The result is exported to the persistent repo/ directory and installed
through one local remote, "senjin-local", which is left disabled: the app
is built locally, so `flatpak update` has nothing to fetch.  To update it,
run this script again.
"""

import glob
import hashlib
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
SELF = Path(__file__).resolve()

APP_ID = "io.github.senjinaleste.Recomp"
DEBUG_ID = APP_ID + ".Debug"
LOCAL_REMOTE = "senjin-local"

RUNTIME_REF = "org.freedesktop.Platform//26.08"
SDK_REF = "org.freedesktop.Sdk//26.08"
REMOTE_CANDIDATES = ("flathub", "flathub-verified_floss", "flathub-floss", "fedora")

WHEELS = "flatpak/wheels"
CAPSTONE = "capstone-5.0.9-py3-none-manylinux_2_17_x86_64.manylinux2014_x86_64.whl"
PEFILE = "pefile-2024.8.26-py3-none-any.whl"
CAPSTONE_SHA256 = "273fd8d747d2e35c88f91450be51a603ecfaafb00d96d9f315dcb8689c86193e"
PEFILE_SHA256 = "76f8b485dcd3b1bb8166f1128d395fa3d87af26360c2358fb75b80019b957c6f"
CAPSTONE_URL = ("https://files.pythonhosted.org/packages/d1/39/"
                "17747862222bb062e86b501f1f148d5ff589b77908b080d30f7f085cbfb7/" + CAPSTONE)
PEFILE_URL = ("https://files.pythonhosted.org/packages/54/16/"
              "12b82f791c7f50ddec566873d5bdd245baa1491bac11d15ffb98aecc8f8b/" + PEFILE)


def output(command):
    """Return a command's stdout, or "" when it fails."""
    try:
        proc = subprocess.run(command, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, text=True)
    except OSError:
        return ""
    return proc.stdout if proc.returncode == 0 else ""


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


def print_install_hint():
    """Systems without Toolbx (Debian, Arch, Alpine, plain Fedora, ...): do not
    touch the host, just explain the command for the local package manager."""
    os_name = "your distribution"
    try:
        for line in Path("/etc/os-release").read_text(encoding="utf-8").splitlines():
            if line.startswith("PRETTY_NAME="):
                os_name = line.split("=", 1)[1].strip().strip('"')
                break
            if line.startswith("NAME=") and os_name == "your distribution":
                os_name = line.split("=", 1)[1].strip().strip('"')
    except OSError:
        pass
    print("  Detected: %s" % os_name, file=sys.stderr)

    hints = (
        ("rpm-ostree", "sudo rpm-ostree install flatpak flatpak-builder",
         "(or install Toolbx: sudo rpm-ostree install toolbox, then reboot)"),
        ("apt", "sudo apt install flatpak flatpak-builder", None),
        ("apt-get", "sudo apt-get install flatpak flatpak-builder", None),
        ("dnf", "sudo dnf install flatpak flatpak-builder", None),
        ("yum", "sudo yum install flatpak flatpak-builder", None),
        ("pacman", "sudo pacman -S flatpak flatpak-builder", None),
        ("zypper", "sudo zypper install flatpak flatpak-builder", None),
        ("apk", "sudo apk add flatpak flatpak-builder", None),
        ("xbps-install", "sudo xbps-install -S flatpak flatpak-builder", None),
        ("eopkg", "sudo eopkg install flatpak flatpak-builder", None),
        ("emerge", "sudo emerge --ask sys-apps/flatpak dev-util/flatpak-builder", None),
        ("nix-env", "nix-env -iA nixpkgs.flatpak nixpkgs.flatpak-builder", None),
        ("guix", "guix install flatpak flatpak-builder", None),
    )
    for tool, command, extra in hints:
        if shutil.which(tool):
            print("  Install them with:", file=sys.stderr)
            print("    %s" % command, file=sys.stderr)
            if extra:
                print("  %s" % extra, file=sys.stderr)
            break
    else:
        print("  Install the packages 'flatpak' and 'flatpak-builder' with your",
              file=sys.stderr)
        print("  distribution's package manager.", file=sys.stderr)
    print("  Then run this script again.", file=sys.stderr)


def run_as_root(command):
    """Run a command as root inside the toolbox.

    Toolbx gives passwordless sudo; if sudo still asks (no TTY under toolbox
    run), -S accepts a newline.  The probe is silent: `sudo -n` prints
    "a password is required" when it cannot use the cached credentials, and
    that is expected inside the toolbox.
    """
    if os.geteuid() == 0:
        return subprocess.run(command)
    probe = subprocess.run(["sudo", "-n", "true"], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL)
    if probe.returncode == 0:
        return subprocess.run(["sudo"] + command)
    return subprocess.run(["sudo", "-S"] + command, input=b"\n")


def update_toolbox_packages():
    """Update the toolbox packages before building.  Only the toolbox is
    touched: on a plain host the script must not run dnf on the user's
    system."""
    if os.environ.get("SENJIN_NO_UPDATE") == "1":
        return
    if os.environ.get("SENJIN_NO_DNF_UPDATE") == "1":
        return
    if not in_toolbox() or not shutil.which("dnf"):
        return
    print("Updating the toolbox packages with dnf (SENJIN_NO_UPDATE=1 skips this)...")
    if run_as_root(["dnf", "upgrade", "--refresh", "-y"]).returncode != 0:
        print("warning: dnf upgrade failed; continuing with the installed packages.",
              file=sys.stderr)


def install_flatpak_packages():
    """Inside the toolbox, install what is missing: Fedora Atomic hosts cannot
    dnf-install it, and the toolbox has passwordless sudo."""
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
    # would not find the remote and `remote-add` would fail with
    # "Remote senjin-local already exists".  Older flatpak has no
    # --show-disabled, so fall back to the plain listing.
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


def install_flatpak_ref(ref):
    if flatpak_ref_installed(ref):
        return True

    # Prefer the user installation: it needs no root and is the same
    # installation flatpak-builder --user uses.
    for remote in REMOTE_CANDIDATES:
        if not flatpak_has_remote("--user", remote):
            continue
        print("Installing %s from %s (user)..." % (ref, remote))
        subprocess.run(["flatpak", "install", "-y", "--user", remote, ref])
        if flatpak_ref_installed(ref):
            return True

    # Fedora normally configures its remotes system-wide, and --user cannot
    # use a system remote.  Try the system installation next.
    for remote in REMOTE_CANDIDATES:
        if not flatpak_has_remote("--system", remote):
            continue
        print("Installing %s from %s (system)..." % (ref, remote))
        subprocess.run(["flatpak", "install", "-y", remote, ref])
        if flatpak_ref_installed(ref):
            return True

    # Last resort: add Flathub as a user remote and install there.
    if not flatpak_has_remote("--user", "flathub"):
        print("Adding the Flathub remote (user)...")
        added = subprocess.run(
            ["flatpak", "remote-add", "--if-not-exists", "--user", "flathub",
             "https://flathub.org/repo/flathub.flatpakrepo"]).returncode == 0
        if added:
            print("Installing %s from flathub (user)..." % ref)
            subprocess.run(["flatpak", "install", "-y", "--user", "flathub", ref])
            if flatpak_ref_installed(ref):
                return True

    print("error: could not install %s" % ref, file=sys.stderr)
    print("  install it manually with:", file=sys.stderr)
    print("    flatpak install -y flathub %s %s" % (RUNTIME_REF, SDK_REF),
          file=sys.stderr)
    print("  (or add Flathub to your user installation and use --user)",
          file=sys.stderr)
    return False


def update_flatpak_ref(ref):
    """Refresh the runtime and SDK that this build uses.  They are updated in
    whichever installation they belong to (user or system); a failure is only
    a warning, so a build still works offline with the installed versions."""
    if os.environ.get("SENJIN_NO_UPDATE") == "1":
        return
    if os.environ.get("SENJIN_NO_FLATPAK_UPDATE") == "1":
        return
    if flatpak_ref_installed(ref, "--user"):
        print("Updating %s (user)..." % ref)
        if subprocess.run(["flatpak", "update", "-y", "--noninteractive",
                           "--user", ref]).returncode != 0:
            print("warning: could not update %s (user); using the installed version."
                  % ref, file=sys.stderr)
    if flatpak_ref_installed(ref, "--system"):
        print("Updating %s (system)..." % ref)
        if subprocess.run(["flatpak", "update", "-y", "--noninteractive",
                           "--system", ref]).returncode != 0:
            print("warning: could not update %s (system); using the installed version."
                  % ref, file=sys.stderr)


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
                url, headers={"User-Agent": "senjin-recomp-build-flatpak"})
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
        print("  expected: %s" % expected, file=sys.stderr)
        raise SystemExit(1)


def main(argv):
    if any(arg in ("-h", "--help") for arg in argv):
        print(__doc__.strip())
        return 0

    # --debug: also install the debug runtime (see the comment at the top).
    # Everything else is the dump path.  Join the remaining words, so spaces
    # work without quotes; shell metacharacters are not special in Python.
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

    # On Fedora Atomic, flatpak-builder lives in a toolbox.  Re-exec there; the
    # global --assumeyes makes `toolbox create` download the Fedora image without
    # asking.  The inner instance installs flatpak-builder with dnf if needed.
    # Without toolbox, point the user at the distribution's package manager.
    if (not in_toolbox() and not in_container()
            and (not shutil.which("flatpak") or not shutil.which("flatpak-builder"))):
        if not shutil.which("toolbox"):
            print("error: flatpak and/or flatpak-builder are missing and toolbox "
                  "is not available.", file=sys.stderr)
            print_install_hint()
            return 1
        name = os.environ.get("SENJIN_TOOLBOX", "senjin-recomp")
        if not toolbox_has_container(name):
            print("Creating the toolbox container %s..." % name)
            print("  (the Fedora toolbox image is downloaded automatically if needed)")
            subprocess.run(["toolbox", "--assumeyes", "create", "--container", name],
                           check=True)
        print("Entering the toolbox container %s..." % name)
        os.environ["SENJIN_IN_TOOLBOX"] = "1"
        os.execvp("toolbox", ["toolbox", "run", "--container", name, "--",
                              "env", "SENJIN_IN_TOOLBOX=1",
                              sys.executable, str(SELF)] + list(argv))

    os.chdir(SCRIPT_DIR)

    update_toolbox_packages()

    # 1. Flatpak tooling.  Inside the toolbox, install what is missing.
    if not shutil.which("flatpak") or not shutil.which("flatpak-builder"):
        if in_toolbox() and shutil.which("dnf"):
            print("Installing flatpak and flatpak-builder in the toolbox...")
            if install_flatpak_packages().returncode != 0:
                print("error: could not install flatpak/flatpak-builder "
                      "automatically.", file=sys.stderr)
                print_install_hint()
                return 1
    if not shutil.which("flatpak"):
        print("error: flatpak is not installed.", file=sys.stderr)
        print_install_hint()
        return 1
    if not shutil.which("flatpak-builder"):
        print("error: flatpak-builder is not installed.", file=sys.stderr)
        print_install_hint()
        return 1

    # 2. The user's game data, under the generic name the manifest expects.
    #    find_game.py resolves the XDG Downloads and Documents folders, checks
    #    the executable hash inside zip/rar/7z dumps and writes a normalized
    #    game.zip.
    find_game = [sys.executable, "tools/find_game.py",
                 "--sha256-file", str(SCRIPT_DIR / "recomp/exe.sha256"),
                 "--output", str(SCRIPT_DIR / "game.zip")]
    if game_input:
        find_game += ["--input", game_input]
    if subprocess.run(find_game).returncode != 0:
        return 1

    # 3. The Freedesktop runtime and SDK required by the manifest.
    if not install_flatpak_ref(RUNTIME_REF):
        return 1
    if not install_flatpak_ref(SDK_REF):
        return 1
    update_flatpak_ref(RUNTIME_REF)
    update_flatpak_ref(SDK_REF)

    # 4. Python build dependencies.  flatpak-builder needs them before it starts
    #    the build, and the build sandbox has no network: fetch the exact wheels
    #    once and keep them in flatpak/wheels/ (ignored by git).
    wheels = Path(WHEELS)
    wheels.mkdir(parents=True, exist_ok=True)
    fetch_wheel(CAPSTONE_URL, wheels / CAPSTONE, CAPSTONE_SHA256)
    fetch_wheel(PEFILE_URL, wheels / PEFILE, PEFILE_SHA256)

    # 5. Build, export and install for the current user.
    #
    #    `flatpak-builder --install` installs the app through throw-away
    #    "<last-id-component>-origin" remotes (recomp-origin, debug-origin, and
    #    recomp1-origin/... when those names are taken).  Those remotes point at
    #    the repository of one particular build, so as soon as the checkout
    #    moves, or the repository is rebuilt elsewhere, every `flatpak update`
    #    prints
    #
    #      No se encontró la ref. «app/io.github.senjinaleste.Recomp/x86_64/master»
    #      en el remoto recomp-origin
    #
    #    and keeps doing it until the remote is deleted.  Deleting the remote
    #    alone is not enough either: flatpak then cannot resolve the origin of
    #    the installed refs and reports "Remote ... not found".
    #
    #    Instead, export into the persistent repo/ directory and install from
    #    one stable local remote, "senjin-local".  The remote is left disabled:
    #    the app is built locally, so `flatpak update` has nothing to fetch, and
    #    a disabled remote cannot fail later (for example if repo/ is deleted).
    #    To update the app, run this script again.

    def origin_of(ref):
        try:
            proc = subprocess.run(["flatpak", "info", "--user", "--show-origin", ref],
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  text=True)
        except OSError:
            return ""
        return proc.stdout.strip() if proc.returncode == 0 else ""

    # Origin remotes used by an app or debug runtime installed by an older
    # version of this script.  They are deleted after the refs have been
    # reinstalled from senjin-local below, never before: deleting them first
    # would leave `flatpak update` with refs whose origin does not exist.
    stale_origins = []
    # `flatpak list --columns=ref` prints refs without the kind prefix
    # (io.github.senjinaleste.Recomp/x86_64/master), unlike `flatpak remote-ls`;
    # accept both spellings.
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
        "flatpak-builder", "--user", "--force-clean", "--disable-rofiles-fuse",
        "--repo=" + str(SCRIPT_DIR / "repo"), "build-dir",
        "io.github.senjinaleste.Recomp.json",
    ])
    if build.returncode != 0:
        return 1

    # The remote URL is a file:// URI; the checkout path may contain spaces.
    repo_uri = (SCRIPT_DIR / "repo").as_uri()

    # Do not add --no-enumerate: flatpak hides the refs of a no-enumerate remote
    # from `flatpak remote-ls` unless it has an xa.main-ref set (see
    # flatpak_dir_list_remote_refs), and `flatpak remote-add` does not set one,
    # so the remote would be listed but appear empty.  The remote is disabled
    # after the install instead, which also keeps it out of app stores and
    # updates.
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

    # Install the app, plus the debug runtime only with --debug: installing the
    # app does not pull its debug extension.
    # `flatpak remote-ls` prints full refs, `flatpak list` prints them without
    # the kind prefix; both spellings are accepted here.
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
        # The remote could not be listed: use the refs the export just wrote
        # (repo/refs/heads/<kind>/<id>/<arch>/<branch>).
        for pattern in (
            str(SCRIPT_DIR / "repo/refs/heads/app" / APP_ID / "*" / "*"),
        ) + ((str(SCRIPT_DIR / "repo/refs/heads/runtime" / DEBUG_ID / "*" / "*"),)
             if with_debug else ()):
            for path in sorted(glob.glob(pattern)):
                if os.path.isfile(path):
                    refs.append(os.path.relpath(
                        path, str(SCRIPT_DIR / "repo/refs/heads")))

    if not refs:
        print("error: %s (%s) does not provide %s"
              % (LOCAL_REMOTE, repo_uri, APP_ID), file=sys.stderr)
        print("  check it with: flatpak remote-ls --user %s" % LOCAL_REMOTE,
              file=sys.stderr)
        return 1

    subprocess.run(["flatpak", "install", "--user", "--reinstall",
                    "--noninteractive", LOCAL_REMOTE] + refs, check=True)

    # The debug runtime is opt-in: remove one left installed by an older build
    # (or installed by hand) so it stops showing up as a pinned runtime in
    # `flatpak uninstall --unused`.  Run the script with --debug to keep it.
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

    # Local builds are updated by running this script, not by `flatpak update`.
    if subprocess.run(["flatpak", "remote-modify", "--user", "--disable",
                       LOCAL_REMOTE]).returncode != 0:
        print("warning: could not disable the %s remote" % LOCAL_REMOTE,
              file=sys.stderr)

    # Now the old origin remotes have no installed refs left.  --force is what
    # makes the deletion work: without it flatpak refuses (and prompts to remove
    # the refs) when a remote still has installed refs.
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
