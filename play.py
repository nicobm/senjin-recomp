#!/usr/bin/env python3
"""Senjin Aleste - native Linux port: run the game (Linux or WSL2/WSLg).

Usage: python3 play.py /path/to/game/folder [options]
       (the folder that contains senxin_aleste_apm3.exe and windata/)

  python3 play.py deps                  install runtime dependencies (Debian/Ubuntu, sudo)
  python3 play.py info                  show the OpenGL renderer that will be used
  python3 play.py sound                 play a 2 s test tone
  python3 play.py <dir> --soft          software rendering (llvmpipe)
  python3 play.py <dir> --capture=N     save a screenshot after N seconds (capture.bmp in the game folder)
  python3 play.py <dir> -v              verbose log
  python3 play.py deck <dir>            Steam Deck package: out/senjin-aleste-deck.tar (see STEAMDECK.md)

Keys: arrows, Enter = Start, Z X C V = Shot / Power-up / Rapid / Blow, P = Pause,
F8 = bezel on/off, F9 = CRT filter, Esc = quit.
Settings: aleste.ini in the game folder (written by launcher.exe on Windows, or
edit it by hand).
"""

import fnmatch
import os
import re
import shutil
import subprocess
import sys
import tarfile
import threading
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BIN = Path(os.environ.get("SA_BIN") or ROOT / "out/senjin_aleste")
PAD = ROOT / "out/windows/aleste_pad.exe"
FFMPEG_URL = ("https://johnvansickle.com/ffmpeg/releases/"
              "ffmpeg-release-amd64-static.tar.xz")
EXCLUDES = ("*.bmp", "capture.req", "*.log", "fd_*")


def wsl():
    try:
        return "microsoft" in Path("/proc/version").read_text(
            encoding="utf-8", errors="replace").lower()
    except OSError:
        return False


def gpu_env():
    # WSL2: OpenGL -> Direct3D 12 -> Windows GPU.
    if wsl():
        os.environ.setdefault("GALLIUM_DRIVER", "d3d12")


def deps():
    commands = [
        ["sudo", "apt-get", "update"],
        ["sudo", "apt-get", "install", "-y",
         "libsdl2-2.0-0", "ffmpeg", "mesa-utils", "libgl1-mesa-dri", "rsync",
         "libfreetype6", "libfontconfig1", "fonts-noto-cjk"],
    ]
    for command in commands:
        try:
            result = subprocess.run(command)
        except OSError as exc:
            print("error: %s" % exc, file=sys.stderr)
            return 1
        if result.returncode != 0:
            return 1
    return 0


def info():
    gpu_env()
    text = ""
    try:
        text = subprocess.run(["glxinfo", "-B"], stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, text=True).stdout
    except OSError:
        pass
    lines = [line for line in text.splitlines()
             if re.search(r"OpenGL renderer|OpenGL core profile version|Accelerated",
                          line)]
    if lines:
        print("\n".join(lines))
    else:
        print("glxinfo not found: python3 play.py deps")
    return 0


def sound():
    command = ["ffmpeg", "-v", "error", "-f", "lavfi",
               "-i", "sine=frequency=440:duration=2", "-f", "pulse", "aleste"]
    try:
        result = subprocess.run(command)
    except OSError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 1
    if result.returncode != 0:
        return 1
    print("tone sent")
    return 0


def excluded(name, patterns):
    return any(fnmatch.fnmatch(name, pattern) for pattern in patterns)


def copy_tree(source, destination, update=False, excludes=EXCLUDES):
    """Copy a game tree, skipping captures, logs and saves unless --update is
    requested (only copy files whose source is newer)."""
    source = Path(source)
    destination = Path(destination)
    seen = set()
    for root, dirs, files in os.walk(source, followlinks=True):
        real = os.path.realpath(root)
        if real in seen:
            dirs[:] = []
            continue
        seen.add(real)
        relative = Path(root).relative_to(source)
        target_dir = destination / relative
        target_dir.mkdir(parents=True, exist_ok=True)
        for name in files:
            if excluded(name, excludes):
                continue
            src = Path(root) / name
            dst = target_dir / name
            try:
                if update and dst.exists() and dst.stat().st_mtime >= src.stat().st_mtime:
                    continue
                shutil.copy2(src, dst, follow_symlinks=True)
            except OSError as exc:
                print("warning: cannot copy %s: %s" % (src, exc), file=sys.stderr)


def put_ini_value(text, section, key, value):
    pattern = re.compile(r"(?m)^\[%s\]\r?\n" % re.escape(section))
    match = pattern.search(text)
    if not match:
        separator = "" if not text or text.endswith("\n") else "\r\n"
        return text + separator + "[%s]\r\n%s=%s\r\n" % (section, key, value)
    body_end = re.search(r"(?m)^\[", text[match.end():])
    end = match.end() + (body_end.start() if body_end else len(text) - match.end())
    body = text[match.end():end]
    replacement, count = re.subn(r"(?m)^%s=.*$" % re.escape(key),
                                 "%s=%s" % (key, value), body)
    if not count:
        replacement = "%s=%s\r\n" % (key, value) + body
    return text[:match.end()] + replacement + text[end:]


def deck_settings(game_dir):
    ini = game_dir / "aleste.ini"
    text = ini.read_text(encoding="latin-1") if ini.exists() else ""
    text = put_ini_value(text, "config", "FULLSCREEN", "1")
    text = put_ini_value(text, "video", "latency", "1")
    ini.write_text(text, encoding="latin-1")

    # The game's own file: fullscreen there too.
    config = game_dir / "config.txt"
    if config.exists():
        text = config.read_text(encoding="latin-1")
        text, count = re.subn(r"(?m)^FULLSCREEN=\d+", "FULLSCREEN=1", text)
        if count:
            config.write_text(text, encoding="latin-1")


DECK_LAUNCHER = '''#!/usr/bin/env python3
"""Senjin Aleste - Steam Deck launcher.

Add this file to Steam as a non-Steam game (see README-SteamDeck.txt).
"""
import os
import subprocess
import sys

D = os.path.dirname(os.path.realpath(__file__))
LOG = os.path.join(D, "deck.log")
BIN = os.path.join(D, "bin")
FONTS = os.path.join(D, "fonts")

for name in os.listdir(BIN):
    path = os.path.join(BIN, name)
    if os.path.isfile(path):
        os.chmod(path, os.stat(path).st_mode | 0o111)

os.environ["PATH"] = BIN + os.pathsep + os.environ.get("PATH", "")
for name in sorted(os.listdir(FONTS)):
    path = os.path.join(FONTS, name)
    if os.path.isfile(path):
        os.environ["SA_FONT"] = path

missing = []
try:
    ldd = subprocess.run(["ldd", os.path.join(BIN, "senjin_aleste")],
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True)
    missing = [line.strip() for line in ldd.stdout.splitlines()
               if "not found" in line]
except OSError as exc:
    missing = [str(exc)]
if missing:
    with open(LOG, "w", encoding="utf-8") as log:
        log.write("Senjin Aleste cannot start: missing system libraries\\n")
        log.write("\\n".join(missing) + "\\n")
    sys.exit(1)

game = os.path.join(D, "game")
with open(LOG, "w", encoding="utf-8") as log:
    proc = subprocess.run([os.path.join(BIN, "senjin_aleste"), "."],
                          cwd=game, stdout=log, stderr=subprocess.STDOUT)
sys.exit(proc.returncode)
'''


def download(url, destination):
    request = urllib.request.Request(
        url, headers={"User-Agent": "senjin-recomp-play"})
    with urllib.request.urlopen(request, timeout=60) as response, \
            open(destination, "wb") as stream:
        shutil.copyfileobj(response, stream, 1 << 20)


def static_ffmpeg(deck_dir, out_dir):
    archive = Path(os.environ.get("FFMPEG_STATIC") or out_dir / "ffmpeg-static.tar.xz")
    if not archive.is_file() or archive.stat().st_size == 0:
        print("downloading (40 MB)...")
        partial = archive.with_name(archive.name + ".part")
        try:
            download(FFMPEG_URL, partial)
            os.replace(partial, archive)
        except (OSError, urllib.error.URLError) as exc:
            try:
                partial.unlink()
            except FileNotFoundError:
                pass
            print("download failed: put a static ffmpeg tar.xz in %s "
                  "(or set FFMPEG_STATIC)" % archive, file=sys.stderr)
            print("  %s" % exc, file=sys.stderr)
            return False

    target = deck_dir / "bin/ffmpeg"
    try:
        with tarfile.open(archive, "r:xz") as bundle:
            member = next((item for item in bundle.getmembers()
                           if item.isfile() and item.name.rstrip("/").split("/")[-1]
                           == "ffmpeg"), None)
            if member is None:
                print("bad ffmpeg archive: %s" % archive, file=sys.stderr)
                return False
            stream = bundle.extractfile(member)
            target.parent.mkdir(parents=True, exist_ok=True)
            with stream, open(target, "wb") as output:
                shutil.copyfileobj(stream, output, 1 << 20)
            target.chmod(0o755)
    except (OSError, tarfile.TarError) as exc:
        print("bad ffmpeg archive: %s (%s)" % (archive, exc), file=sys.stderr)
        return False
    return True


def japanese_font():
    for pattern in ("Noto Sans CJK JP:lang=ja", ":lang=ja"):
        try:
            proc = subprocess.run(["fc-match", "-f", "%{file}", pattern],
                                  stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, text=True)
        except OSError:
            return None
        candidate = Path(proc.stdout.strip()) if proc.returncode == 0 else None
        if candidate and candidate.is_file():
            return candidate
    return None


def build_deck(game_argument):
    if not game_argument:
        print("usage: python3 play.py deck /path/to/game/folder "
              "(senxin_aleste_apm3.exe + windata/)", file=sys.stderr)
        return 1
    game = Path(game_argument).resolve()
    if not (game / "senxin_aleste_apm3.exe").is_file() or not (game / "windata").is_dir():
        print("usage: python3 play.py deck /path/to/game/folder "
              "(senxin_aleste_apm3.exe + windata/)", file=sys.stderr)
        return 1
    if not BIN.is_file() or not os.access(BIN, os.X_OK):
        print("out/senjin_aleste not found: build it first with "
              "./build.py /path/to/senxin_aleste_apm3.exe", file=sys.stderr)
        return 1

    out_dir = ROOT / "out/deck"
    deck_dir = out_dir / "senjin-aleste-deck"
    if deck_dir.exists():
        shutil.rmtree(deck_dir)
    for folder in ("bin", "fonts", "game"):
        (deck_dir / folder).mkdir(parents=True, exist_ok=True)

    print("== game binary")
    shutil.copy2(BIN, deck_dir / "bin/senjin_aleste")

    print("== ffmpeg (static build, decodes the game's xWMA sound)")
    if not static_ffmpeg(deck_dir, out_dir):
        return 1

    print("== Japanese font")
    font = japanese_font()
    if font is None:
        print("no Japanese font found: python3 play.py deps", file=sys.stderr)
        return 1
    shutil.copy2(font, deck_dir / "fonts" / font.name)

    print("== game files (copied from %s)" % game)
    copy_tree(game, deck_dir / "game")

    deck_settings(deck_dir / "game")

    launcher = deck_dir / "aleste-deck.py"
    launcher.write_text(DECK_LAUNCHER, encoding="utf-8")
    launcher.chmod(0o755)
    for name in ("senjin_aleste", "ffmpeg"):
        (deck_dir / "bin" / name).chmod(0o755)

    readme = ROOT / "STEAMDECK.md"
    if readme.is_file():
        shutil.copy2(readme, deck_dir / "README-SteamDeck.txt")

    print("== archive")
    archive = out_dir / "senjin-aleste-deck.tar"
    with tarfile.open(archive, "w") as bundle:
        bundle.add(deck_dir, arcname="senjin-aleste-deck")
    size = archive.stat().st_size
    human = "%.1f MB" % (size / (1024 * 1024)) if size >= 1024 * 1024 \
        else "%.1f KB" % (size / 1024)
    print("done: %s (%s). Copy it to the Steam Deck and follow "
          "README-SteamDeck.txt." % (archive, human))
    return 0


def tee_game(command, cwd, log_path):
    """Run the game, writing its output to the console and the log (tee)."""
    with open(log_path, "wb") as log:
        proc = subprocess.Popen(command, cwd=str(cwd), stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT)
        assert proc.stdout is not None
        for chunk in iter(lambda: proc.stdout.read(4096), b""):
            try:
                sys.stdout.buffer.write(chunk)
                sys.stdout.buffer.flush()
            except (AttributeError, OSError):
                pass
            log.write(chunk)
            log.flush()
        proc.wait()
    return proc.returncode


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__.strip())
        return 0

    command = argv[0]
    if command == "deps":
        return deps()
    if command == "info":
        return info()
    if command == "sound":
        return sound()
    if command == "deck":
        return build_deck(argv[1] if len(argv) > 1 else "")

    game = Path(command).resolve()
    args = argv[1:]
    if not (game / "senxin_aleste_apm3.exe").is_file() or not (game / "windata").is_dir():
        print("not a game folder (senxin_aleste_apm3.exe + windata/ expected): %s"
              % game, file=sys.stderr)
        return 1
    if not BIN.is_file() or not os.access(BIN, os.X_OK):
        print("out/senjin_aleste not found: build it first with "
              "./build.py /path/to/senxin_aleste_apm3.exe", file=sys.stderr)
        return 1
    if not shutil.which("ffmpeg") or not japanese_font():
        print("missing runtime dependencies (ffmpeg, a Japanese font): "
              "python3 play.py deps", file=sys.stderr)
        return 1

    capture = 0
    forwarded = []
    for arg in args:
        if arg == "--soft":
            os.environ["LIBGL_ALWAYS_SOFTWARE"] = "1"
        elif arg.startswith("--capture="):
            try:
                capture = int(arg.split("=", 1)[1])
            except ValueError:
                capture = 0
        else:
            forwarded.append(arg)

    run_dir = game
    if wsl() and str(game).startswith("/mnt/"):
        # Windows drives are slow from WSL2: play from a copy on the Linux disk
        # (saves are kept there; settings come from the original).
        run_dir = Path(os.environ.get("ALESTE_DIR")
                       or Path.home() / ".local/share/senjin-aleste/game")
        run_dir.mkdir(parents=True, exist_ok=True)
        print("== copying the game to %s" % run_dir)
        copy_tree(game, run_dir, update=True, excludes=("*.bmp", "capture.req"))
        ini = game / "aleste.ini"
        if ini.is_file():
            shutil.copy2(ini, run_dir / "aleste.ini")

    if "LIBGL_ALWAYS_SOFTWARE" not in os.environ:
        gpu_env()

    try:
        (run_dir / "capture.req").unlink()
    except FileNotFoundError:
        pass

    timer = None
    if capture > 0:
        def request_capture():
            try:
                (run_dir / "capture.req").touch()
            except OSError:
                pass
        timer = threading.Timer(capture, request_capture)
        timer.daemon = True
        timer.start()

    pad = None
    if wsl() and PAD.is_file():
        # WSL2 cannot see USB gamepads: Windows-side XInput relay over
        # localhost TCP.
        port = os.environ.get("SA_PADNET") or "47011"
        os.environ["SA_PADNET"] = port
        pad = subprocess.Popen([str(PAD), port], cwd=str(PAD.parent))

    try:
        tee_game([str(BIN), "."] + forwarded, run_dir,
                 run_dir / "senjin_aleste.log")
    finally:
        if timer is not None:
            timer.cancel()
        if pad is not None:
            pad.terminate()
            try:
                pad.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pad.kill()

    # Settings changed in the game go back to the original folder.
    if run_dir != game:
        ini = run_dir / "aleste.ini"
        if ini.is_file():
            shutil.copy2(ini, game / "aleste.ini")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
