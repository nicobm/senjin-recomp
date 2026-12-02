#!/usr/bin/env python3
"""Senjin Aleste launcher inside the Flatpak.

/app is read-only, but the game writes config.txt, aleste.ini, save.dat,
rankings and replays in its folder.  On first start the game data is copied
to the app's data folder (~/.var/app/...) and the game runs from there.

Wayland only: the manifest does not expose X11 and SDL uses its wayland
driver.
"""

import glob
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

APP_ID = "io.github.senjinaleste.Recomp"
SRC_DIR = Path("/app/share/senjin-aleste/game")


def writable_home():
    # Flatpak sets XDG_DATA_HOME to ~/.var/app/$APP_ID/data.  Keep the fallback
    # inside ~/.var/app too: that directory is always writable, even with
    # --nofilesystem=home.
    data_home = os.environ.get("XDG_DATA_HOME")
    if data_home:
        return Path(data_home)
    return Path.home() / ".var/app" / APP_ID / "data"


def copy_missing(source, destination):
    """Copy only files that are not there yet: settings and saves are never
    overwritten when the Flatpak is updated."""
    for root, dirs, files in os.walk(source):
        relative = Path(root).relative_to(source)
        target_dir = destination / relative
        target_dir.mkdir(parents=True, exist_ok=True)
        for name in files:
            target = target_dir / name
            if not target.exists():
                try:
                    shutil.copy2(Path(root) / name, target)
                except OSError as exc:
                    print("Senjin Aleste: no se pudo copiar %s: %s"
                          % (name, exc), file=sys.stderr)


def make_writable(folder):
    folder = Path(folder)
    try:
        os.chmod(folder, os.stat(folder).st_mode | stat.S_IWUSR)
    except OSError:
        pass
    for root, dirs, files in os.walk(folder):
        for name in dirs + files:
            path = os.path.join(root, name)
            try:
                mode = os.stat(path).st_mode
                os.chmod(path, mode | stat.S_IWUSR)
            except OSError:
                pass


def is_virtio():
    if os.environ.get("SENJIN_VIRTIO") == "1":
        return True
    for uevent in glob.glob("/sys/class/drm/card*/device/uevent"):
        try:
            if "virtio" in Path(uevent).read_text(errors="replace").lower():
                return True
        except OSError:
            pass
    return False


def choose_renderer(virtio):
    renderer = os.environ.get("SENJIN_RENDERER", "")
    if os.environ.get("SENJIN_SOFTWARE_GL") == "1":
        return "soft"
    if renderer:
        return renderer
    return "gl" if virtio else "zink"


def remove_env(name):
    os.environ.pop(name, None)


def main(argv):
    game_dir = writable_home() / "senjin-aleste/game"
    game_dir.mkdir(parents=True, exist_ok=True)

    if not (game_dir / "senxin_aleste_apm3.exe").exists():
        print("Senjin Aleste: copiando los datos del juego a %s (primera vez)..."
              % game_dir)

    copy_missing(SRC_DIR, game_dir)

    # The files in /app are read-only; the game must be able to rewrite
    # config.txt and aleste.ini in its working directory.
    make_writable(game_dir)

    if not (game_dir / "senxin_aleste_apm3.exe").exists():
        print("Senjin Aleste: no se pudieron copiar los datos del juego.",
              file=sys.stderr)
        return 1

    # ---- Renderizador ----
    # El port dibuja con OpenGL 3.3.  En una VM con virtio-gpu el OpenGL lo da
    # virgl; en una GPU real preferimos Vulkan mediante zink (OpenGL sobre
    # Vulkan de Mesa).  zink no crea un Vulkan: necesita un Vulkan que funcione,
    # y si no lo hay vuelve solo a OpenGL.  Por eso en la VM usamos virgl
    # directamente.
    #
    # SENJIN_RENDERER=gl|zink|soft tiene la última palabra.
    # SENJIN_SOFTWARE_GL=1 usa llvmpipe (OpenGL por software).
    virtio = is_virtio()
    renderer = choose_renderer(virtio)

    # Solo Wayland: sin socket X11 en el sandbox, SDL no puede caer en XWayland.
    if not os.environ.get("WAYLAND_DISPLAY"):
        print("Senjin Aleste: hace falta una sesión Wayland "
              "(este Flatpak no incluye X11).", file=sys.stderr)
        return 1
    os.environ["SDL_VIDEODRIVER"] = "wayland"

    if renderer == "soft":
        remove_env("MESA_LOADER_DRIVER_OVERRIDE")
        remove_env("GALLIUM_DRIVER")
        os.environ["LIBGL_ALWAYS_SOFTWARE"] = "1"
    elif renderer == "gl":
        remove_env("MESA_LOADER_DRIVER_OVERRIDE")
        remove_env("GALLIUM_DRIVER")
        remove_env("LIBGL_ALWAYS_SOFTWARE")
        # En una VM virtio solo hay Vulkan si el host habilita Venus en QEMU.
        # Apagamos los ICDs para que nada intente enumerarlo al arrancar.
        os.environ.setdefault("VK_DRIVER_FILES", "/nonexistent")
    elif renderer == "zink":
        remove_env("GALLIUM_DRIVER")
        remove_env("LIBGL_ALWAYS_SOFTWARE")
        os.environ["MESA_LOADER_DRIVER_OVERRIDE"] = "zink"
        # Comprobamos que zink tenga un Vulkan utilizable de verdad.  Si no lo
        # hay, Mesa cae a llvmpipe (software) y el juego iría lentísimo: en ese
        # caso volvemos a OpenGL nativo.  La sonda usa el mismo SDL/GL que el
        # juego y devuelve la cadena del renderizador.
        try:
            probe = subprocess.run(["/app/bin/senjin_aleste", "--gl-probe"],
                                   stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, text=True).stdout
        except OSError:
            probe = ""
        lowered = probe.lower()
        zink_ok = "zink" in lowered and not any(
            name in lowered for name in ("llvmpipe", "lavapipe", "swrast",
                                         "softpipe"))
        if not zink_ok:
            print("Senjin Aleste: Vulkan no disponible; se usa OpenGL nativo.",
                  file=sys.stderr)
            remove_env("MESA_LOADER_DRIVER_OVERRIDE")
            remove_env("GALLIUM_DRIVER")
            renderer = "gl"
    else:
        print("Senjin Aleste: renderizador desconocido '%s' "
              "(usá gl, zink o soft)." % renderer, file=sys.stderr)
        return 1

    if renderer == "soft":
        print("Senjin Aleste: OpenGL por software (llvmpipe).")
    elif renderer == "gl":
        if virtio:
            print("Senjin Aleste: OpenGL por hardware (virtio/virgl).")
        else:
            print("Senjin Aleste: OpenGL por hardware.")
    elif renderer == "zink":
        print("Senjin Aleste: Vulkan (OpenGL sobre Vulkan con zink).")
    print("Senjin Aleste: Wayland nativo.")

    # The game reads aleste.ini / config.txt from the current directory.
    os.chdir(game_dir)
    os.execv("/app/bin/senjin_aleste",
             ["/app/bin/senjin_aleste", str(game_dir)] + list(argv))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
