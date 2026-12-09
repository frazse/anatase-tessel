"""Headless regression tests; never invoke real Steam or inspect host processes."""
import importlib.util
import json
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]

def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / "steam-input" / filename)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

auto = load("autofix", "steam-input-autofix.py")
meta = load("metadata", "application-metadata.py")
launcher = load("launcher", "steam-launcher-integration.py")

class LauncherTests(unittest.TestCase):
    def test_stock_exec(self):
        data = "[Desktop Entry]\nExec=/usr/bin/flatpak run --branch=stable --arch=x86_64 --command=steam --file-forwarding org.anatase.Steam @@u %U @@\n"
        self.assertIn("Exec=/usr/bin/steam-tessel %U\n", launcher.rewrite(data))
        self.assertIsNone(launcher.rewrite("Exec=flatpak run --env=FOO=bar org.anatase.Steam\n"))

    def test_autostart_backup(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/"steam.desktop"
            before = "[Desktop Entry]\nExec=flatpak run org.anatase.Steam -silent\nHidden=true\n"
            p.write_text(before)
            launcher.migrate(p)
            self.assertIn("Exec=/usr/bin/steam-tessel -silent",p.read_text())
            self.assertIn("Hidden=true",p.read_text())
            self.assertEqual(p.with_suffix(".desktop.anatase-original").read_text(),before)
            launcher.migrate(p)
            self.assertEqual(p.with_suffix(".desktop.anatase-original").read_text(),before)


class FocusTests(unittest.TestCase):
    def test_signed_shortcut_and_exclusions(self):
        for mod in (auto, meta):
            self.assertEqual(mod.app_ids([b"SteamLaunch", b"AppId=-1119492166", b"AppId=0", b"AppId=413080"]), {3175475130})
            self.assertEqual(mod.app_ids([b"AppId=1942280"]), set())

    def test_direct_game(self):
        with patch.object(auto, "process_class_app") as fallback:
            self.assertEqual(auto.resolve({"app_id": "steam_app_1942280"}, {1942280}), 1942280)
            fallback.assert_not_called()

    def test_no_focus_or_games(self):
        self.assertEqual(auto.resolve(None, {1942280}), auto.DESKTOP)
        self.assertEqual(auto.resolve({"app_id": "steam_app_1942280"}, set()), auto.DESKTOP)

    def test_unrelated_window_and_executable_match(self):
        with patch.object(auto, "process_class_app", return_value=None):
            self.assertEqual(auto.resolve({"app_id": "firefox", "title": "Brotato"}, {1942280}), auto.DESKTOP)
            self.assertEqual(auto.resolve({"app_id": "steam_app_123"}, {1942280}), auto.DESKTOP)
        with patch.object(auto, "process_class_app", return_value=3175475130):
            self.assertEqual(auto.resolve({"app_id": "wow.exe"}, {3175475130}), 3175475130)

    def test_explicit_title_fallback(self):
        window = {"app_id": "steam_app_0", "title": "Brotato"}
        with patch.object(auto, "process_class_app", return_value=None):
            self.assertEqual(auto.resolve(window, {1942280}), auto.DESKTOP)
            self.assertEqual(auto.resolve(window, {1942280}, "Brotato"), 1942280)
            self.assertEqual(auto.resolve(window, {1942280, 3431300}, "Brotato"), auto.DESKTOP)

    def test_normalization(self):
        self.assertEqual(auto.normalized_name("Brotato.x86_64"), "brotato")
        self.assertEqual(auto.normalized_name("WOW.EXE"), "wow.exe")

    def snapshot(self, events):
        result = subprocess.CompletedProcess([], 0, "\n".join(map(json.dumps, events)), "")
        with patch.object(auto.subprocess, "run", return_value=result):
            return auto.snapshot("fake-helper")

    def test_snapshot_focus_and_close(self):
        w = {"event": "window", "id": 1, "activated": True, "app_id": "wow.exe"}
        other = {"event": "window", "id": 2, "activated": True}
        active, windows = self.snapshot([w, other, {"event": "closed", "id": 2}, {"event": "ready"}])
        self.assertEqual(active, w)
        self.assertEqual(windows, [w])

    def test_snapshot_ambiguous_or_minimized(self):
        w = {"event": "window", "id": 1, "activated": True}
        other = dict(w, id=2)
        self.assertIsNone(self.snapshot([w, other, {"event": "ready"}])[0])
        self.assertIsNone(self.snapshot([dict(w, minimized=True), {"event": "ready"}])[0])

    def test_snapshot_not_ready(self):
        with self.assertRaises(RuntimeError):
            self.snapshot([])

    def test_force_uri(self):
        with patch.object(auto.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "", "")) as run:
            self.assertTrue(auto.force(1942280))
            self.assertEqual(run.call_args.args[0], ["flatpak", "run", auto.STEAM, "steam://forceinputappid/1942280"])
        with patch.object(auto.subprocess, "run", side_effect=subprocess.TimeoutExpired("flatpak", 10)):
            self.assertFalse(auto.force(1942280))

class ActivationTests(unittest.TestCase):
    def test_activation_log(self):
        with tempfile.TemporaryDirectory() as d:
            tracker = auto.ActivationLog()
            tracker.path = Path(d)/"controller.txt"
            tracker.path.write_text("Queueing activation for controller: 1 app: 413080\n")
            tracker.reset()
            self.assertFalse(tracker.matches(413080))
            with tracker.path.open("a") as f:
                f.write("Queueing activation for controller: 1 app: 1942280\n")
            tracker.poll()
            self.assertTrue(tracker.matches(1942280))
            self.assertFalse(tracker.matches(413080))

    def test_signed_activation(self):
        with tempfile.TemporaryDirectory() as d:
            tracker = auto.ActivationLog()
            tracker.path = Path(d)/"controller.txt"
            tracker.reset()
            tracker.path.write_text("Queueing activation for controller: 1 app: -1119492166\n")
            tracker.poll()
            self.assertTrue(tracker.matches(3175475130))

    def test_focus_changes_and_retry_policy(self):
        game = 3175475130
        desktop = auto.DESKTOP
        self.assertTrue(auto.should_request(game, desktop, {game}, 12, 11, 10))
        self.assertTrue(auto.should_request(desktop, game, {game}, 14, 13, 12))
        self.assertTrue(auto.should_request(game, desktop, {game}, 16, 15, 14))
        self.assertFalse(auto.should_request(game, game, {game}, 18, 15, 16))
        self.assertTrue(auto.should_request(game, game, {game}, 36, 15, 16))
        self.assertFalse(auto.should_request(desktop, None, set(), 100, 90, 0))
        self.assertTrue(auto.should_request(desktop, game, set(), 100, 98, 95))
        self.assertFalse(auto.should_request(game, desktop, {game}, 12, 11.9, 10))

    def test_stable_client_identity(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            def process(pid, start, extest=False, flatpak=False):
                p = root/str(pid)
                p.mkdir()
                (p/"comm").write_text("steam")
                fields = ["S"]+["0"]*18+[str(start)]
                (p/"stat").write_text(f"{pid} (steam) "+" ".join(fields))
                (p/"maps").write_text("libextest.so" if extest else "")
                if flatpak:
                    (p/"root").mkdir()
                    (p/"root/.flatpak-info").write_text("[Application]\nname=org.anatase.Steam\n")
                return p
            process(123, 50)
            process(456, 100, flatpak=True)
            process(789, 200, extest=True)
            with patch.object(auto,"PROC",root):
                self.assertEqual(auto.steam_instance(),(200,789))
                process(999, 300, extest=True)
                self.assertEqual(auto.steam_instance(),(200,789))
                (root/"789"/"maps").write_text("")
                (root/"999"/"maps").write_text("")
                self.assertEqual(auto.steam_instance(),(100,456))


class MetadataTests(unittest.TestCase):
    def test_binary_shortcut(self):
        data = (b"\x00shortcuts\0\x000\0\x02appid\0" + struct.pack("<I", 3175475130)
                + b"\x01appname\0World of Warcraft Forever\0\x08\x08\x08")
        v = meta.binary_vdf(data)["shortcuts"]["0"]
        self.assertEqual(v["appid"], 3175475130)
        self.assertEqual(v["appname"], "World of Warcraft Forever")

    def test_invalid_vdf(self):
        with self.assertRaises(ValueError):
            meta.binary_vdf(b"\xffbad\0")

    def test_manifest_field(self):
        self.assertEqual(meta.field('"name" "Brotato"', "name"), "Brotato")
        self.assertEqual(meta.field('"other" "Brotato"', "name"), "")

    def test_hidden_entry_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as d, patch.object(meta, "APPS", Path(d)):
            existing = set()
            meta.entry("steam_app_1942280", "Brotato", "steam_icon_1942280", "steam steam://rungameid/1942280", existing)
            p = Path(d) / "steam_app_1942280.desktop"
            before = p.read_text()
            self.assertIn("NoDisplay=true\n", before)
            self.assertIn("StartupWMClass=steam_app_1942280\n", before)
            self.assertIn("X-Anatase-Tessel-Generated=true\n", before)
            meta.entry("steam_app_1942280", "Wrong", "wrong", "false", set())
            self.assertEqual(p.read_text(), before)
            meta.entry("../bad", "Bad", "bad", "false", set())
            meta.entry("bad", "Bad\nExec=wrong", "bad", "false", set())
            self.assertEqual(list(Path(d).iterdir()), [p])

    def test_existing_catalog_entry(self):
        with tempfile.TemporaryDirectory() as d, patch.object(meta, "APPS", Path(d)):
            meta.entry("wow.exe", "WoW", "wow", "false", {"wow.exe"})
            self.assertEqual(list(Path(d).iterdir()), [])

    def test_icon_cache(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            grid = root / "grid"
            grid.mkdir()
            p = grid / "3175475130_icon.png"
            p.touch()
            self.assertEqual(meta.steam_icon(3175475130, root, root), str(p))
            self.assertEqual(meta.steam_icon(1942280, root, None), "steam_icon_1942280")

    def test_umu_no_match(self):
        with tempfile.TemporaryDirectory() as d, patch.object(meta, "PROC", Path(d)):
            self.assertIsNone(meta.standalone_umu_identity("wow.exe", "WoW"))
            self.assertIsNone(meta.standalone_umu_identity("firefox", "Firefox"))

    def test_umu_metadata_only(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            p = root/"123"
            p.mkdir()
            game = root/"game"
            game.mkdir()
            exe = game/"Test_Game.exe"
            exe.write_bytes(b"not a PE")
            (p/"cwd").symlink_to(game)
            (p/"comm").write_text("Test_Game.exe")
            (p/"cmdline").write_bytes(b"Test_Game.exe\0")
            (p/"environ").write_bytes(b"GAMEID=umu-default\0")
            with patch.object(meta, "PROC", root), patch.object(meta, "ICONS", root/"icons"):
                self.assertEqual(meta.standalone_umu_identity("Test_Game.exe", "private title"),
                                 ("Test Game", "application-x-executable", "/usr/bin/false"))
                (p/"environ").write_bytes(b"SteamAppId=123\0")
                self.assertIsNone(meta.standalone_umu_identity("Test_Game.exe", "private title"))

    def test_hash_icon_and_upgrade(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            cache = root/"appcache/librarycache/123"
            cache.mkdir(parents=True)
            icon = cache/("a"*40+".jpg")
            icon.touch()
            with patch.object(meta, "image_size", return_value=(32,32)), patch.object(meta, "APPS",root/"apps"):
                self.assertEqual(meta.steam_icon(123,root,None), str(icon))
                meta.entry("steam_app_123","Game","steam_icon_123","false",set())
                meta.entry("steam_app_123","Game",str(icon),"false",{"steam_app_123"})
                p = meta.APPS/"steam_app_123.desktop"
                self.assertIn("Icon="+str(icon),p.read_text())

    def test_executable_match(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)/"Megabonk"
            root.mkdir()
            exe = root/"Megabonk.exe"
            exe.touch()
            (root/"Uninstall.exe").touch()
            with patch.object(meta,"INSTALL_DIRS",{3405340:(root,"Megabonk")}):
                self.assertEqual(meta.installed_executable(3405340),exe)

    def test_non_pe_rejected(self):
        with self.assertRaises(ValueError):
            meta.extract(b"not an executable")

if __name__ == "__main__":
    unittest.main()
