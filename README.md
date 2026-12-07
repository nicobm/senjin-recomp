# Senjin Aleste — Flatpak port

A native **Linux x86-64** build of the arcade shooter *Senjin Aleste* (M2, ALL.Net P-ras Multi Ver.3 / APM3 version),
made by **static recompilation** of the original Windows executable into C, plus a hand-written native system layer
(SDL2, OpenGL 3.3, FreeType). No Wine, no emulator, no interpreter.

`build.py` is the only build script: it generates the C from *your* executable, builds the Flatpak from
[`io.github.senjinaleste.Recomp.yml`](io.github.senjinaleste.Recomp.yml) and installs it. The app is **Wayland only**
and runs **without network access** (`--unshare=network`).

> **Legal notice.** This repository contains **no part of the game**: no executable, no data, no generated code, no binaries
> built from it. You need your own copy of the game. The build script translates *your* executable on *your* machine.
> Senjin Aleste is © M2 / its respective owners. This project is not affiliated with or endorsed by them.
> Do not open issues asking where to get the game.

Version: see [`VERSION`](VERSION) and [`CHANGELOG.md`](CHANGELOG.md).

## Status
- Fully playable: graphics, sound, music, voices, Japanese system texts, keyboard and gamepad (with rumble).
- Aime (player card) screens are skipped automatically.
- Options: playfield only without bezel (F8), CRT filter (F9), 60 Hz limiter.
- 100 % Wayland, no X11 fallback; the Flatpak sandbox has no network.

Tested with the executable whose SHA-256 is in [`recomp/exe.sha256`](recomp/exe.sha256) (title screen "VER. 1.02").
Other builds will not match `recomp/recomp_info.json`.

## Build and install

```sh
python3 build.py ["/path/to/your/dump.zip"]     # also .rar / .7z / a folder; auto-search if omitted
```

`build.py` uses `flatpak-builder` and the YAML manifest, and installs the Freedesktop runtime and SDK from the
**system `flathub` remote**. An installed `flatpak-builder` is used directly; without it the script re-executes
itself inside a Toolbx container, and with neither it explains how to install `flatpak-builder` natively or with
Distrobox. If the `flathub` remote is
disabled, `pkexec` opens GNOME's administrator password dialog to enable it. All build sources are local; the two
Python wheels needed by the recompiler are fetched once into `flatpak/wheels/`.

Use `python3 build.py --debug` to also install the `.Debug` runtime (only useful with `gdb`). See
[FLATPAK.md](FLATPAK.md) for details and troubleshooting.

Every build/tool/test script is Python. Run the repository checks with:

```sh
python3 -m unittest discover -s tests -v
```

## Play

Launch it from the desktop entry, or:

```sh
flatpak run io.github.senjinaleste.Recomp
```

`config.txt`, `aleste.ini`, saves, rankings and replays live in
`~/.var/app/io.github.senjinaleste.Recomp/data/senjin-aleste/game` and survive updates.

Gamepads are read through SDL2: every connected pad works at once. Pads SDL knows (Xbox, PlayStation, Switch Pro,
Steam Deck / Steam Input...) use the Xbox layout by position; extra mappings can go in `gamecontrollerdb.txt` in the
game folder (or `SDL_GAMECONTROLLERCONFIG`). Other joysticks (arcade sticks and encoders) use a generic layout: hat or
first two axes = D-pad, buttons 1-8 = A B X Y LB RB Back Start.

Sound and music are xWMA streams decoded with `ffmpeg` bundled in the Flatpak.

## Controls
| | Keyboard | Gamepad (default) |
|---|---|---|
| Move | Arrows or W A S D | D-pad / left stick |
| Start / confirm | Enter | Start |
| Shot | Z or J | A |
| Power-up | X or K | B |
| Rapid shot | C or L | X |
| Blow | V or I | Y |
| Pause (the whole game, sound included; screen dims) | P or Pause | Select / Back (View) |
| Fullscreen on/off | F11 or Alt+Enter | — |
| TATE mode on/off (vertical monitor) | F7 | — |
| Bezel on/off | F8 | — |
| CRT filter level | F9 | — |
| Quit | Esc | — |

The gamepad's **Start** button is the game's Start/confirm input, exactly like **Enter** on the keyboard; **Select / Back (View)** pauses and dims the screen, like **P** and **Pause** on the keyboard. Movement (arrows or W A S D) and shooting (Z X C V or J K L I) are unchanged.

The left stick works exactly like the D-pad. Both keyboard layouts (arrows + Z X C V, W A S D + J K L I) work at the same time; letter keys are read by **physical position** (shown here with their QWERTY names), so they sit in the same places on AZERTY, QWERTZ and other layouts (on AZERTY: Z Q S D to move, W X C V for the buttons). Menus confirm with **Shot**. The gamepad buttons can be reassigned with `BUTTON_*` in `aleste.ini`.

## Settings: `aleste.ini`
Edit it by hand in the game folder (`~/.var/app/io.github.senjinaleste.Recomp/data/senjin-aleste/game`). Section `[config]` is synchronised with the game's own `config.txt` at start-up: values set here go to the game, and values the game changed itself (menu cursors) come back to `aleste.ini`. Main keys:

```ini
[config]
FULLSCREEN=0              ; also toggled in game with F11 / Alt+Enter (borderless, saved)
DISP_SCALE_X=300          ; 300 % or more for the CRT filter
DISP_SCALE_Y=300
LANGUAGE=1                ; 0 Japanese, 1 English
BUTTON_01=11              ; Shot      (launcher numbers: 1-4 D-pad, 5 Start, 6 Back, 9 LB, 10 RB, 11 A, 12 B, 13 X, 14 Y)
BUTTON_02=12              ; Power-up
BUTTON_03=13              ; Rapid shot
BUTTON_04=14              ; Blow
BUTTON_PAUSE=6            ; Select / Back (View): in-game pause, screen dims
BUTTON_RESET=0
[video]
crt=0                     ; 0-3 (F9)
nobezel=0                 ; 1 = playfield only, full screen height, proportional width (F8)
tate=0                    ; 1 = TATE: playfield only, turned 90 degrees for a vertical monitor, scaled to fill (F7)
tate_dir=1                ; TATE: 1 = monitor turned clockwise, 2 = counter-clockwise
latency=1                 ; frames the graphics driver may queue: 0 = driver default, 1 = one (default), 2 = none (lowest input lag, more GPU load)
[apm]
aime=0                    ; 1 = keep the Aime card screens and the title card shown after Start
```

The game follows the system language (English or Japanese; `LANGUAGE=0/1` above).

Known limitation of `nobezel=1` and `tate=1`: texts drawn outside the playfield ("PRESS START BUTTON" in attract mode, system messages at the bottom) are hidden.

## Troubleshooting
| Variable | Effect |
|---|---|
| `SA_FPS=n` | frame limiter (default 60, 0 = off) |
| `SA_PERF=1` | time per frame in the log |
| `SA_NODRAW=1` | run without drawing (measures game logic) |
| `SA_AUDIO_LOG=1` | audio mixer log |
| `SA_XINPUT=1` | let the game read XInput itself (normally off: inputs go through the APM3 layer) |
| `SA_FONT=path` | force a font file for Japanese texts |
| `SA_KEYTEST=1` | F1-F12 press raw arcade inputs 3-14; arcade inputs traced in the log |
| `SA_VPAD=1` / `2` | test: SDL virtual gamepad / generic joystick driven by the `SA_PADNET` relay |

`kill -USR1 <pid>` prints a report of the Windows APIs called so far. Unhandled instructions or unknown indirect jumps are logged with their original address.

## How it works
```
senxin_aleste_apm3.exe ──x86recomp.py──▶ recomp/gen/*.c  (one C function per x86 function)
                                               │
native/ (KERNEL32, USER32, D3D9→OpenGL, XAudio2, GDI, DirectInput, APM3) ─┤──gcc──▶ out/senjin_aleste
kit/recomp_x86/x86rt.c (runtime helpers) ───────────────────────────────┘
```
- The game keeps its original 32-bit addresses inside a reserved 4 GB block; the PE image is loaded at 0x400000, imports point to native functions.
- CPU state (registers, flags, XMM, x87) is per-thread C state; indirect calls go through an address -> function table.
- Details: [`docs/recompilation.md`](docs/recompilation.md), [`docs/engine-map.md`](docs/engine-map.md), [`kit/recomp_x86/README.md`](kit/recomp_x86/README.md).

## Layout
| Path | Content |
|---|---|
| `native/` | native system layer (Linux) |
| `recomp/` | `recomp_info.json` (function boundaries / jump tables exported from Ghidra — addresses only), `gen.py`, expected exe hash |
| `kit/recomp_x86/` | the x86 -> C generator and its runtime, Ghidra export script |
| `kit/crt/`, `kit/launcher/`, `kit/version/` | CRT filter, launcher sources and version stamping (legacy Windows tooling) |
| `src/apm3/`, `src/pad/` | legacy Windows DLL / gamepad relay sources (not built by `build.py`) |
| `tools/ghidra/` | analysis scripts |
| `docs/` | documentation and analysis data (addresses only) |

Source comments and some log messages are still in French.

## License
MIT for the code in this repository (see [`LICENSE`](LICENSE)). The game itself is not covered.
