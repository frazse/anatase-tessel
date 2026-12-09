#!/usr/bin/env python3
"""Temporary Steam Input profile switcher for Tessel + Anatase Flatpak Steam."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import time

DESKTOP = 413080
STEAM = "org.anatase.Steam"
PROC = Path("/proc")
EXCLUDED = {0, 769, DESKTOP, 443510}


def log(message):
    print(message, flush=True)


def app_ids(argv):
    if b"SteamLaunch" not in argv:
        return set()
    return {int(m[1]) & 0xffffffff for arg in argv
            if (m := re.fullmatch(rb"AppId=(-?[0-9]+)", arg))} - EXCLUDED


def scan_games():
    games = set()
    for p in PROC.iterdir():
        try:
            if not p.name.isdigit() or p.stat().st_uid != os.getuid():
                continue
            if (p / "comm").read_text().strip() != "reaper":
                continue
            games.update(app_ids((p / "cmdline").read_bytes().split(b"\0")))
        except OSError:
            pass
    return games


def steam_running():
    result = subprocess.run(["flatpak", "ps", "--columns=application"],
                            capture_output=True, text=True, timeout=5, check=True)
    return STEAM in result.stdout.split()


def steam_instance():
    """Track a stable Steam client process, not transient Flatpak helpers.

    Prefer the tested Extest-bearing client. Without Extest, only accept
    Steam processes whose sandbox identifies itself as Anatase Steam.
    """
    clients = []
    for p in PROC.iterdir():
        try:
            if not p.name.isdigit() or p.stat().st_uid != os.getuid():
                continue
            if (p / "comm").read_text().strip() != "steam":
                continue
            stat = (p / "stat").read_text().rsplit(")", 1)[1].split()
            if stat[0] in ("Z", "X"):
                continue
            identity = (int(stat[19]), int(p.name))
            try:
                extest = b"libextest.so" in (p / "maps").read_bytes()
            except OSError:
                extest = False
            if extest:
                clients.append((0, identity))
                continue
            try:
                import configparser
                cfg = configparser.ConfigParser(interpolation=None)
                cfg.read(p / "root/.flatpak-info")
                if cfg.get("Application", "name", fallback="") == STEAM:
                    clients.append((1, identity))
            except (OSError, configparser.Error):
                pass
        except (OSError, ValueError, IndexError):
            continue
    return min(clients)[1] if clients else None


def should_request(target, applied, games, now, changed, attempted):
    """The physically tested v7.2 policy; log observations never gate it."""
    return bool(games or applied not in (None, DESKTOP)) and now - changed >= 0.5 and (
        (target != applied and now - attempted >= 1)
        or (target != DESKTOP and now - attempted >= 20)
    )


class ActivationLog:
    """Track queued activations, not a guarantee of actual hardware layout."""
    def __init__(self):
        self.path = Path.home()/".local/share/Steam/logs/controller.txt"
        self.key = None
        self.offset = 0
        self.pending = b""
        self.profiles = {}

    def reset(self):
        self.key = None
        self.offset = 0
        self.pending = b""
        self.profiles.clear()
        try:
            s = self.path.stat()
            self.key = (s.st_dev, s.st_ino)
            self.offset = s.st_size
        except OSError:
            pass

    def poll(self):
        try:
            with self.path.open("rb") as f:
                s = os.fstat(f.fileno())
                key = (s.st_dev, s.st_ino)
                if key != self.key or s.st_size < self.offset:
                    self.key, self.offset, self.pending = key, 0, b""
                    self.profiles.clear()
                f.seek(self.offset)
                data = self.pending + f.read(262144)
                self.offset = f.tell()
            lines = data.split(b"\n")
            self.pending = lines.pop()
            for line in lines:
                m = re.search(rb"Queueing activation for controller: (\d+) app: (-?\d+)", line)
                if m:
                    controller, app = int(m[1]), int(m[2]) & 0xffffffff
                    if self.profiles.get(controller) != app:
                        log(f"Observed queued activation: controller {controller}, AppID {app}")
                    self.profiles[controller] = app
        except OSError:
            pass

    def matches(self, target):
        return bool(self.profiles) and all(v == target for v in self.profiles.values())


def process_app(pid, games):
    """Resolve a host process through Steam's launch environment or ancestry."""
    visited = set()
    while pid > 1 and pid not in visited:
        visited.add(pid)
        p = PROC / str(pid)
        try:
            if p.stat().st_uid != os.getuid():
                break
            env = dict(item.split(b"=", 1) for item in
                       (p / "environ").read_bytes().split(b"\0") if b"=" in item)
            for key in (b"SteamAppId", b"SteamGameId", b"SteamOverlayGameId"):
                raw = env.get(key, b"")
                if raw.isdigit():
                    number = int(raw)
                    for app in (number, number >> 32):
                        if app in games:
                            return app
        except OSError:
            pass
        try:
            ids = app_ids((p / "cmdline").read_bytes().split(b"\0")) & games
            if len(ids) == 1:
                return next(iter(ids))
            pid = int((p / "stat").read_text().rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            break
    return None


def executable_names(p):
    names = set()
    for getter in (
        lambda: (p / "comm").read_text().strip(),
        lambda: os.readlink(p / "exe"),
        lambda: os.fsdecode((p / "cmdline").read_bytes().split(b"\0", 1)[0]),
    ):
        try:
            name = getter().replace("\\", "/").rsplit("/", 1)[-1]
            if name:
                names.add(name.casefold())
        except OSError:
            pass
    return names


def normalized_name(name):
    # Native Linux builds often append a platform/architecture suffix.
    return re.sub(r"[._-](?:x86_64|x86|amd64|aarch64|linux64|linux32|linux|64|32)$", "", name.casefold())


def process_class_app(cls, games):
    # Match the actual executable name, never a free-form window title.
    # Require all matching processes to resolve to the same Steam AppID.
    if not cls or cls.casefold() in {"steam", "steam_app_0"}:
        return None
    ids = set()
    for p in PROC.iterdir():
        try:
            if not p.name.isdigit() or p.stat().st_uid != os.getuid():
                continue
            names = executable_names(p)
            if not any(normalized_name(name) == normalized_name(cls) for name in names):
                continue
            ids.add(process_app(int(p.name), games))
        except OSError:
            pass
    if len(ids) == 1:
        return next(iter(ids))
    return None


def resolve(window, games, game_title=None, game_class="steam_app_0"):
    if not window or not games:
        return DESKTOP
    cls = window.get("app_id", "")
    title = window.get("title", "")
    match = re.fullmatch(r"steam_app_([0-9]+)", cls, re.I)
    if match and int(match[1]) in games:
        return int(match[1])
    app = process_class_app(cls, games)
    if app is not None:
        return app
    # Some XWayland games report steam_app_0. Only use the single-game
    # fallback for a matching game title explicitly supplied by the tester.
    if (len(games) == 1 and game_title
            and cls.casefold() == game_class.casefold()
            and game_title.casefold() in title.casefold()):
        return next(iter(games))
    return DESKTOP


def snapshot(helper):
    r = subprocess.run([helper, "--snapshot"], capture_output=True,
                       text=True, timeout=5, check=True)
    windows = {}
    ready = False
    for line in r.stdout.splitlines():
        event = json.loads(line)
        if event.get("event") == "window":
            windows[event["id"]] = event
        elif event.get("event") == "closed":
            windows.pop(event["id"], None)
        elif event.get("event") == "ready":
            ready = True
    if not ready:
        raise RuntimeError("Tessel window helper did not become ready")
    active = [w for w in windows.values()
              if w.get("activated") and not w.get("minimized")]
    # Do not pick a game arbitrarily if the compositor reports conflicting focus.
    return (active[0] if len(active) == 1 else None), list(windows.values())


def force(app):
    try:
        # Physically verified URI delivery. Caller checks the Steam client
        # immediately before invoking this; a shutdown race remains possible.
        cmd = ["flatpak", "run", STEAM, f"steam://forceinputappid/{app}"]
        r = subprocess.run(cmd,
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                           text=True, timeout=10)
        if r.returncode:
            log(f"Steam URI failed: {r.returncode}: {r.stderr[-300:]}")
            return False
        log(f"Requested Steam Input AppID {app}")
        return True
    except (OSError, subprocess.TimeoutExpired) as e:
        log(f"Steam URI failed: {e}")
        return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--game-title", help="Unique game window title substring for steam_app_0 fallback")
    parser.add_argument("--game-class", default="steam_app_0", help="Exact window class for title fallback")
    parser.add_argument("--verbose", action="store_true", help="Log window titles for troubleshooting")
    parser.add_argument("--inspect", action="store_true", help="List detected game processes and executable names")
    parser.add_argument("--helper", help="Override Tessel window helper path")
    parser.add_argument("--force", type=int, help="Send one profile request and exit (stop the watcher first)")
    args = parser.parse_args()
    if args.inspect:
        games = scan_games()
        log(f"Running Steam AppIDs: {sorted(games)}")
        for p in PROC.iterdir():
            try:
                if not p.name.isdigit() or p.stat().st_uid != os.getuid():
                    continue
                app = process_app(int(p.name), games)
                if app is not None:
                    log(f"{app}: PID {p.name}: {sorted(executable_names(p))}")
            except OSError:
                pass
        return
    if args.force is not None:
        if not steam_running():
            parser.error("Steam is not running")
        raise SystemExit(0 if force(args.force) else 1)
    helper = args.helper or next((p for p in [
        "/usr/lib/tessel/tessel-dock-toplevel",
        "/usr/libexec/tessel/tessel-dock-toplevel",
        shutil.which("tessel-dock-toplevel"),
        "/usr/lib/tessel/tessel-shell-toplevel",
    ] if p and os.access(p, os.X_OK)), None)
    if not helper:
        parser.error("Tessel window helper not found; specify --helper")
    if not os.environ.get("WAYLAND_DISPLAY"):
        parser.error("Run from a terminal in the Tessel desktop session")
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    applied = candidate = last_focus = last_games = last_states = None
    instance = None
    ready_at = 0.0
    activation = ActivationLog()
    changed = attempted = 0.0
    log(f"AutoFix v7.2: Watching Tessel focus via {helper}; Ctrl+C to stop.")
    try:
        while True:
            current = steam_instance()
            if current != instance:
                instance = current
                applied = candidate = last_focus = last_games = None
                activation.reset()
                ready_at = time.monotonic() + 30
                attempted = 0.0
                if instance:
                    log("Steam instance changed; allowing 30 seconds for initialization")
            if not instance or time.monotonic() < ready_at:
                time.sleep(2)
                continue
            activation.poll()
            games = scan_games()
            if not games:
                window, windows = None, []
            else:
                window, windows = snapshot(helper)
            states = sorted((str(w.get("app_id")), str(w.get("title")), bool(w.get("activated")), bool(w.get("minimized"))) for w in windows)
            if args.verbose and states != last_states:
                log(f"Windows (class, title, active, minimized): {states!r}")
                last_states = states
            focus = (window.get("app_id"), window.get("title")) if window else None
            if games != last_games:
                log(f"Running Steam AppIDs: {sorted(games)}")
                last_games = games
            if focus != last_focus:
                if args.verbose:
                    log(f"Focus: {focus!r}")
                last_focus = focus
            target = resolve(window, games, args.game_title, args.game_class)
            now = time.monotonic()
            if candidate != target:
                candidate, changed = target, now
                log(f"Target layout: {target}")
            if should_request(target, applied, games, now, changed, attempted):
                attempted = now
                if steam_instance() == instance and force(target):
                    applied = target
            time.sleep(0.75)
    except KeyboardInterrupt:
        log("Stopping.")
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as e:
        log(f"Stopped: {e}")
        raise SystemExit(1)
    finally:
        # No URI on session teardown: never revive a stopping Steam client.
        pass


if __name__ == "__main__":
    main()
