"""Repository checks for the Python tooling.

Run from the repository root:

    python3 -m unittest discover -s tests -v
"""

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {".git", "__pycache__", "out", "repo", "build-dir", "recomp/gen",
             "recomp/build", ".flatpak-builder"}


def repository_files(suffix):
    files = []
    for root, dirs, names in os.walk(ROOT):
        dirs[:] = sorted(name for name in dirs
                         if name not in SKIP_DIRS
                         and not name.startswith(".flatpak-builder"))
        for name in sorted(names):
            if name.endswith(suffix):
                files.append(Path(root) / name)
    return files


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ScriptsTest(unittest.TestCase):
    def test_no_shell_scripts_left(self):
        leftovers = [path.relative_to(ROOT) for path in repository_files(".sh")]
        self.assertEqual(leftovers, [],
                         "shell scripts still in the repository: %s" % leftovers)

    def test_python_scripts_are_valid(self):
        scripts = repository_files(".py")
        self.assertGreater(len(scripts), 5)
        for script in scripts:
            with self.subTest(script=str(script.relative_to(ROOT))):
                source = script.read_text(encoding="utf-8")
                compile(source, str(script), "exec")

    def test_python_entry_points_have_shebang(self):
        for name in ("build.py", "recomp/gen.py",
                     "flatpak/senjin-aleste-launch.py"):
            path = ROOT / name
            with self.subTest(script=name):
                self.assertTrue(path.is_file(), "%s is missing" % name)
                # They are invoked with `python3 ...`, so the executable bit
                # is not required (GitHub's file API stores them as 0644).
                self.assertTrue(path.read_text(encoding="utf-8")
                                .startswith("#!/usr/bin/env python3"),
                                "%s has no python3 shebang" % name)

    def test_single_build_script(self):
        for name in ("build-flatpak.py", "build_native.py", "build_windows.py",
                     "kit/launcher/build.py", "play.py", "STEAMDECK.md",
                     "io.github.senjinaleste.Recomp.json"):
            with self.subTest(script=name):
                self.assertFalse((ROOT / name).exists(),
                                 "%s should be gone" % name)

    def test_help_does_not_need_a_build_environment(self):
        proc = subprocess.run([sys.executable, str(ROOT / "build.py"), "--help"],
                              stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue((proc.stdout + proc.stderr).strip(),
                        "build.py printed no help")


class ManifestTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.path = ROOT / "io.github.senjinaleste.Recomp.yml"
        cls.text = cls.path.read_text(encoding="utf-8")

    def test_command_is_the_python_launcher(self):
        self.assertIn("command: senjin-aleste-launch.py", self.text)

    def test_build_runs_python(self):
        self.assertIn("python3 build.py --native data/senxin_aleste_apm3.exe",
                      self.text)
        self.assertNotIn("sh ./build.sh", self.text)

    def test_wayland_and_no_network(self):
        self.assertIn("--socket=wayland", self.text)
        self.assertIn("--unshare=network", self.text)
        self.assertNotIn("--socket=x11", self.text)
        self.assertNotIn("--share=network", self.text)

    def test_launcher_source_exists(self):
        self.assertIn("path: flatpak/senjin-aleste-launch.py", self.text)
        for name in ("flatpak/senjin-aleste-launch.py",
                     "flatpak/io.github.senjinaleste.Recomp.desktop",
                     "flatpak/io.github.senjinaleste.Recomp.svg",
                     "flatpak/io.github.senjinaleste.Recomp.metainfo.xml"):
            self.assertTrue((ROOT / name).is_file(), "%s is missing" % name)

    def test_desktop_entry_uses_the_python_launcher(self):
        desktop = (ROOT / "flatpak/io.github.senjinaleste.Recomp.desktop").read_text(
            encoding="utf-8")
        self.assertIn("Exec=senjin-aleste-launch.py", desktop)


class RecompTest(unittest.TestCase):
    def test_expected_hash(self):
        digest = (ROOT / "recomp/exe.sha256").read_text(
            encoding="utf-8").split()[0]
        self.assertEqual(len(digest), 64)
        int(digest, 16)

    def test_function_map_is_valid(self):
        data = json.loads((ROOT / "recomp/recomp_info.json").read_text(
            encoding="utf-8"))
        self.assertIsInstance(data["functions"], list)
        self.assertTrue(data["functions"])
        self.assertIn("entry", data["functions"][0])


class InputDefaultsTest(unittest.TestCase):
    def test_select_pauses_and_start_confirms(self):
        # Select/Back (XInput no. 6) pauses; Start (no. 5) stays the game's
        # Start/confirm input, like Enter on the keyboard.
        for name in ("native/sa_config.c", "src/apm3/apm3.c"):
            with self.subTest(source=name):
                self.assertIn("{ 11, 12, 13, 14, 6, 0 }",
                              (ROOT / name).read_text(encoding="utf-8"))
        self.assertIn("f5=config/BUTTON_PAUSE|pad|Pause||6",
                      (ROOT / "launcher.ini").read_text(encoding="utf-8"))
        self.assertIn("if (s.btn & 0x10) press(5);",
                      (ROOT / "src/apm3/apm3.c").read_text(encoding="utf-8"))
        self.assertIn("if (b & 0x10) PRESS(5);",
                      (ROOT / "native/sa_misc.c").read_text(encoding="utf-8"))


class FindGameTest(unittest.TestCase):
    def test_folder_is_normalized_into_a_zip(self):
        with tempfile.TemporaryDirectory(prefix="senjin-find-") as temporary:
            work = Path(temporary)
            game = work / "dump"
            (game / "windata").mkdir(parents=True)
            exe = game / "senxin_aleste_apm3.exe"
            exe.write_bytes(b"fake executable")
            (game / "windata" / "data.bin").write_bytes(b"data")
            import hashlib
            digest = hashlib.sha256(exe.read_bytes()).hexdigest()
            (work / "exe.sha256").write_text(
                "%s  senxin_aleste_apm3.exe\n" % digest, encoding="utf-8")
            output = work / "game.zip"

            proc = subprocess.run(
                [sys.executable, str(ROOT / "tools/find_game.py"),
                 "--sha256-file", str(work / "exe.sha256"),
                 "--output", str(output), "--input", str(game)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            with zipfile.ZipFile(output) as archive:
                names = archive.namelist()
            self.assertIn("senxin_aleste_apm3.exe", names)
            self.assertIn("windata/data.bin", names)

            (work / "exe.sha256").write_text(
                "%s  senxin_aleste_apm3.exe\n" % ("0" * 64), encoding="utf-8")
            failed = subprocess.run(
                [sys.executable, str(ROOT / "tools/find_game.py"),
                 "--sha256-file", str(work / "exe.sha256"),
                 "--output", str(work / "bad.zip"), "--input", str(game)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            self.assertNotEqual(failed.returncode, 0)
            self.assertIn("unsupported", failed.stderr)


if __name__ == "__main__":
    unittest.main()
