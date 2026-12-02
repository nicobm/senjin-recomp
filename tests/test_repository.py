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

    def test_entry_points_are_executable(self):
        for name in ("build-flatpak.py", "build.py", "build_native.py",
                     "build_windows.py", "play.py", "recomp/gen.py",
                     "kit/launcher/build.py",
                     "flatpak/senjin-aleste-launch.py"):
            path = ROOT / name
            with self.subTest(script=name):
                self.assertTrue(path.is_file(), "%s is missing" % name)
                self.assertTrue(os.access(path, os.X_OK), "%s is not executable" % name)
                self.assertTrue(path.read_text(encoding="utf-8")
                                .startswith("#!/usr/bin/env python3"),
                                "%s has no python3 shebang" % name)

    def test_launchers_are_python(self):
        module = load_module("senjin_play", ROOT / "play.py")
        self.assertTrue(module.DECK_LAUNCHER.startswith("#!/usr/bin/env python3"))
        self.assertNotIn(".sh", module.DECK_LAUNCHER)
        compile(module.DECK_LAUNCHER, "aleste-deck.py", "exec")

    def test_help_does_not_need_a_build_environment(self):
        for name in ("build-flatpak.py", "play.py", "build.py"):
            with self.subTest(script=name):
                proc = subprocess.run([sys.executable, str(ROOT / name), "--help"],
                                      stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE, text=True)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertTrue((proc.stdout + proc.stderr).strip(),
                                "%s printed no help" % name)


class ManifestTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.path = ROOT / "io.github.senjinaleste.Recomp.json"
        cls.manifest = json.loads(cls.path.read_text(encoding="utf-8"))

    def test_command_is_the_python_launcher(self):
        self.assertEqual(self.manifest["command"], "senjin-aleste-launch.py")

    def test_build_runs_python(self):
        commands = []
        for module in self.manifest["modules"]:
            commands.extend(module.get("build-commands", []))
        joined = "\n".join(commands)
        self.assertIn("python3 build.py data/senxin_aleste_apm3.exe", joined)
        self.assertNotIn("sh ./build.sh", joined)

    def test_launcher_source_exists(self):
        sources = []
        for module in self.manifest["modules"]:
            sources.extend(module.get("sources", []))
        paths = [source.get("path") for source in sources if source.get("path")]
        self.assertIn("flatpak/senjin-aleste-launch.py", paths)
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
