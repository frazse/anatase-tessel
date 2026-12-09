#!/usr/bin/env python3
"""Route stock Steam shortcuts through the desktop-aware wrapper.

Only migrate recognizable stock Exec lines. Keep user customizations and
disabled autostart state; never touch a Flatpak export or systemwide override.
"""
import os
from pathlib import Path
import re
import tempfile

APP = "org.anatase.Steam"
MARK = "X-Anatase-Tessel-Launcher=true"

def rewrite(data):
    lines = []
    changed = False
    for line in data.splitlines(keepends=True):
        if re.fullmatch(r"TryExec=(?:/usr/bin/)?flatpak\n?", line):
            line = "TryExec=/usr/bin/steam-tessel\n"
        m = re.fullmatch(r"Exec=(?:/usr/bin/)?flatpak\s+run\s+((?:--[^\s]+\s+)*)org\.anatase\.Steam(?:\s+(.*?))?\n?", line)
        if m:
            options = m[1].split()
            # Do not silently drop nonstandard launch options.
            if all(x == "--file-forwarding" or x == "--command=steam" or x == "--arch=x86_64" or x == "--branch=stable" for x in options):
                args = m[2] or ""
                args = re.sub(r"(?:^|\s)@@u?(?=\s|$)", "", args).strip()
                line = "Exec=/usr/bin/steam-tessel" + (" "+args if args else "") + "\n"
                changed = True
        lines.append(line)
    return "".join(lines) if changed else None

def atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w",dir=path.parent,delete=False) as f:
        f.write(data)
        tmp = Path(f.name)
    try:
        tmp.chmod(0o644)
        os.replace(tmp,path)
    finally:
        tmp.unlink(missing_ok=True)

def migrate(path, source=None):
    if path.is_symlink():
        return
    try:
        original = path.read_text() if path.exists() else None
        if original is not None:
            data = original
        elif source is not None:
            data = source.read_text()
        else:
            return
        updated = rewrite(data)
        if not updated or updated == original:
            return
        # Retain exact original contents once for user-owned files.
        if original is not None:
            backup = path.with_suffix(".desktop.anatase-original")
            try:
                with backup.open("x") as f:
                    f.write(original)
            except FileExistsError:
                pass
        if path.is_symlink() or (path.exists() and path.read_text() != original):
            return
        atomic(path,updated)
        print(f"Steam integration: {path}",flush=True)
    except OSError as e:
        print(f"Steam integration skipped {path}: {e}",flush=True)

def main():
    home = Path.home()
    data = Path(os.environ.get("XDG_DATA_HOME",home/".local/share"))
    config = Path(os.environ.get("XDG_CONFIG_HOME",home/".config"))
    exports = (home/".local/share/flatpak/exports/share/applications",Path("/var/lib/flatpak/exports/share/applications"))
    target = data/"applications"/f"{APP}.desktop"
    source = next((p/f"{APP}.desktop" for p in exports if (p/f"{APP}.desktop").is_file()),None)
    migrate(target,source)
    # Steam may create a legacy steam.desktop or a Flatpak-ID autostart file.
    for name in (f"{APP}.desktop","steam.desktop","steam-tessel.desktop"):
        migrate(config/"autostart"/name)

if __name__ == "__main__":
    main()
