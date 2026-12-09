#!/usr/bin/env python3
"""Generate locally installed Steam and AppImage metadata for Tessel."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import struct
import configparser
import tempfile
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



def extract(data):
    def u16(p): return struct.unpack_from("<H", data, p)[0]
    def u32(p): return struct.unpack_from("<I", data, p)[0]
    if data[:2] != b"MZ":
        raise ValueError("Not a Windows executable")
    pe = u32(60)
    if data[pe:pe+4] != b"PE\0\0":
        raise ValueError("Invalid PE signature")
    count, optsize = u16(pe+6), u16(pe+20)
    opt = pe+24
    magic = u16(opt)
    if magic not in (0x10b, 0x20b):
        raise ValueError("Unsupported PE format")
    dd = opt + (96 if magic == 0x10b else 112)
    if dd+24 > opt+optsize:
        raise ValueError("Missing resource directory")
    root_rva, root_size = u32(dd+16), u32(dd+20)
    if not root_rva or not root_size:
        raise ValueError("No resources")
    sections = []
    for i in range(count):
        p = opt+optsize+40*i
        vsize, va, rawsize, raw = struct.unpack_from("<IIII", data, p+8)
        sections.append((va, rawsize, raw))

    def offset(rva, size):
        for va, rawsize, raw in sections:
            delta = rva-va
            if 0 <= delta and delta+size <= rawsize and raw+delta+size <= len(data):
                return raw+delta
        raise ValueError("Unmapped resource")

    root = offset(root_rva, root_size)
    def entries(rel):
        if rel+16 > root_size:
            raise ValueError("Invalid resource directory")
        p = root+rel
        n = u16(p+12)+u16(p+14)
        if rel+16+n*8 > root_size:
            raise ValueError("Invalid resource entries")
        return [struct.unpack_from("<II", data, p+16+i*8) for i in range(n)]

    def resources(kind):
        result = {}
        for name, child in entries(0):
            if name != kind or not child & 0x80000000:
                continue
            for ident, sub in entries(child & 0x7fffffff):
                if not sub & 0x80000000:
                    continue
                for _, leaf in entries(sub & 0x7fffffff):
                    if leaf & 0x80000000 or leaf+16 > root_size:
                        continue
                    rva, size = struct.unpack_from("<II", data, root+leaf)
                    start = offset(rva, size)
                    result.setdefault(ident, data[start:start+size])
        return result

    icons = resources(3)
    for group in resources(14).values():
        if len(group) < 6:
            continue
        reserved, kind, n = struct.unpack_from("<HHH", group)
        if reserved or kind != 1 or not n or len(group) < 6+14*n:
            continue
        records = []
        for i in range(n):
            meta = group[6+14*i:6+14*i+14]
            ident = struct.unpack_from("<H", meta, 12)[0]
            img = icons.get(ident)
            if img:
                records.append((meta[:8], img))
        if not records:
            continue
        pos = 6+16*len(records)
        header = bytearray(struct.pack("<HHH", 0, 1, len(records)))
        for meta, img in records:
            header.extend(meta+struct.pack("<II", len(img), pos))
            pos += len(img)
        return bytes(header)+b"".join(img for _, img in records)
    raise ValueError("No valid icon group found")


HOME=Path.home()
DATA=Path(os.environ.get("XDG_DATA_HOME", str(HOME/".local/share")))
APPS=DATA/"applications"
ICONS=DATA/"icons/anatase-tessel-generated"

def unescape(s):
    return re.sub(r'\\(["\\])',r'\1',s)

def field(s,k):
    m=re.search(r'"'+re.escape(k)+r'"\s+"((?:\\.|[^"\\])*)"',s,re.I)
    return unescape(m[1]) if m else ""

def binary_vdf(data):
    pos=0
    def string():
        nonlocal pos
        end=data.index(b"\0",pos)
        value=data[pos:end].decode("utf-8","replace")
        pos=end+1
        return value
    def obj(depth=0):
        nonlocal pos
        if depth>16: raise ValueError("VDF nesting limit")
        result={}
        while pos<len(data):
            typ=data[pos]; pos+=1
            if typ==8: return result
            key=string().casefold()
            if typ==0: value=obj(depth+1)
            elif typ==1: value=string()
            elif typ==2:
                value=struct.unpack_from("<I",data,pos)[0]; pos+=4
            elif typ==7:
                value=struct.unpack_from("<Q",data,pos)[0]; pos+=8
            else: raise ValueError(f"Unknown VDF type {typ}")
            result[key]=value
        return result
    return obj()

INSTALL_DIRS = {}

def metadata():
    games={}
    INSTALL_DIRS.clear()
    for root in (HOME/".local/share/Steam",HOME/".steam/steam",HOME/".var/app/org.anatase.Steam/.local/share/Steam"):
        if not root.is_dir(): continue
        libs=[root]
        try:
            vdf=(root/"steamapps/libraryfolders.vdf").read_text(errors="replace")
            libs.extend(Path(unescape(x)) for x in re.findall(r'"path"\s+"((?:\\.|[^"\\])*)"',vdf))
        except OSError: pass
        for lib in libs:
            for f in (lib/"steamapps").glob("appmanifest_*.acf"):
                try:
                    app=int(f.stem.split("_")[-1]); manifest=f.read_text(errors="replace")
                    name=field(manifest,"name")
                    directory=field(manifest,"installdir")
                    if name:
                        games[app]=(name,root,None)
                        if directory and Path(directory).name == directory and directory not in (".",".."):
                            INSTALL_DIRS[app]=(lib/"steamapps/common"/directory,name)
                except (OSError,ValueError): pass
        for f in (root/"userdata").glob("*/config/shortcuts.vdf"):
            try:
                for v in binary_vdf(f.read_bytes()).get("shortcuts",{}).values():
                    app,name=v.get("appid"),v.get("appname")
                    if isinstance(app,int) and isinstance(name,str) and name:
                        games[app]=(name,root,f.parent)
            except (OSError,ValueError,struct.error,AttributeError): pass
    return games

def image_size(path):
    try:
        import gi
        gi.require_version('GdkPixbuf', '2.0')
        from gi.repository import GdkPixbuf
        _, w, h = GdkPixbuf.Pixbuf.get_file_info(str(path))
        return w, h
    except Exception:
        return 0, 0

def hashed_icon(cache, app):
    candidates = []
    for p in (cache/str(app)).glob("*"):
        if not re.fullmatch(r"[a-fA-F0-9]{40}\.(?:jpg|jpeg|png)", p.name, re.I) or not p.is_file():
            continue
        w,h = image_size(p)
        if w == h and 16 <= w <= 512:
            candidates.append((w, str(p)))
    return max(candidates)[1] if candidates else None

def installed_executable(app):
    info = INSTALL_DIRS.get(app)
    if not info:
        return None
    directory,name = info
    normalize = lambda s: re.sub(r"[^a-z0-9]", "", s.casefold())
    names = {normalize(name), normalize(directory.name)} - {""}
    matches = set()
    try:
        for folder in (directory, *[p for p in directory.iterdir() if p.is_dir() and not p.is_symlink()]):
            for p in folder.iterdir():
                if p.suffix.casefold() == ".exe" and normalize(p.stem) in names and p.is_file() and not p.is_symlink():
                    matches.add(p)
    except OSError:
        return None
    return next(iter(matches)) if len(matches) == 1 else None

EXE_ICON_ATTEMPTS = {}

def executable_icon(app):
    exe = installed_executable(app)
    if not exe:
        return None
    try:
        import hashlib
        s = exe.stat()
        if s.st_size > 512*1024*1024:
            return None
        key = hashlib.sha256(os.fsencode(exe)+f":{s.st_size}:{s.st_mtime_ns}".encode()).hexdigest()[:20]
        target = ICONS/f"steam-{app}-{key}.png"
        if target.is_file():
            return str(target)
        if EXE_ICON_ATTEMPTS.get(app) == key:
            return None
        EXE_ICON_ATTEMPTS[app] = key
        data = extract(exe.read_bytes())
        count = struct.unpack_from("<H",data,4)[0]
        if max((data[6+16*i] or 256 for i in range(count)), default=0) < 64:
            return None
        with tempfile.NamedTemporaryFile(suffix=".ico") as f:
            f.write(data); f.flush()
            return png(f.name,target)
    except Exception:
        return None

def steam_icon(app,root,config):
    if config:
        for ext in ("png","jpg","jpeg"):
            p=config/"grid"/f"{app}_icon.{ext}"
            if p.is_file(): return str(p)
    if not config:
        icon = executable_icon(app)
        if icon: return icon
    cache=root/"appcache/librarycache"
    for p in [cache/f"{app}_icon.jpg",cache/f"{app}_icon.png",
              *list((cache/str(app)).glob("*/icon.*")), *list((cache/str(app)).glob("icon.*"))]:
        if p.is_file(): return str(p)
    return hashed_icon(cache,app) or f"steam_icon_{app}"

def installed_classes():
    from gi.repository import Gio
    result=set()
    for info in Gio.AppInfo.get_all():
        if info.get_id(): result.add(info.get_id().removesuffix(".desktop").casefold())
        if hasattr(info,"get_startup_wm_class"):
            cls=info.get_startup_wm_class()
            if cls: result.add(cls.casefold())
    return result

def entry(cls,name,icon,command,existing):
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,200}",cls) or cls in (".",".."): return
    path=APPS/f"{cls}.desktop"
    if path.is_symlink(): return
    if any(c in str(v) for v in (name,icon,command) for c in "\r\n\0"): return
    APPS.mkdir(parents=True,exist_ok=True)
    name=name.replace(chr(92),chr(92)*2)
    data=f"[Desktop Entry]\nType=Application\nName={name}\nExec={command}\nIcon={icon}\nStartupWMClass={cls}\nNoDisplay=true\nX-Anatase-Tessel-Generated=true\n"
    try:
        if path.exists():
            old = path.read_text()
            if "X-Anatase-Tessel-Generated=true" not in old.splitlines(): return
            current = next((line[5:] for line in old.splitlines() if line.startswith("Icon=")), "")
            if current == str(icon): return
            weak = current.startswith("steam_icon_") or current == "application-x-executable"
            if "/appcache/librarycache/" in current:
                weak = image_size(Path(current))[0] < 64
            generated = current.startswith(str(ICONS)+"/")
            if not (weak or generated) or not Path(icon).is_file(): return
            if generated and not str(icon).startswith(str(ICONS)+"/"): return
            if weak and not current.startswith("steam_icon_") and current != "application-x-executable" and image_size(Path(icon))[0] <= image_size(Path(current))[0]: return
            updated = re.sub(r"^Icon=.*$", lambda _: "Icon="+str(icon), old, count=1, flags=re.M)
            if updated != old:
                with tempfile.NamedTemporaryFile(mode="w",dir=APPS,delete=False) as tmp:
                    tmp.write(updated)
                    temporary = Path(tmp.name)
                try:
                    if not path.is_symlink() and path.read_text() == old:
                        os.replace(temporary,path)
                        log(f"Updated {path.name}: [{icon}]")
                finally:
                    temporary.unlink(missing_ok=True)
            return
        if cls.casefold() in existing: return
        with path.open("x") as f: f.write(data)
        log(f"Added {path.name}: {name} [{icon}]")
        existing.add(cls.casefold())
    except FileExistsError: pass

def png(source,target):
    import gi
    gi.require_version('GdkPixbuf', '2.0')
    from gi.repository import GdkPixbuf
    ICONS.mkdir(parents=True,exist_ok=True)
    GdkPixbuf.Pixbuf.new_from_file_at_scale(str(source),256,256,True).savev(str(target),"png",[],[])
    return str(target)

def pe_icon(cls,app,games):
    target=ICONS/f"{app}-{cls}.png"
    if target.is_file(): return str(target)
    for p in PROC.iterdir():
        try:
            if not p.name.isdigit() or p.stat().st_uid!=os.getuid(): continue
            if cls.casefold() not in executable_names(p) or process_app(int(p.name),games)!=app: continue
            candidates=[]
            try: candidates.extend(q for q in (p/"cwd").iterdir() if q.name.casefold()==cls.casefold())
            except OSError: pass
            argv=os.fsdecode((p/"cmdline").read_bytes().split(b"\0",1)[0])
            if argv[:3].casefold()=="z:\\":
                candidates.append(Path("/"+argv[3:].replace("\\","/")))
            for exe in candidates:
                if not exe.is_file() or exe.stat().st_size>512*1024*1024: continue
                try:
                    with tempfile.NamedTemporaryFile(suffix=".ico") as f:
                        f.write(extract(exe.read_bytes())); f.flush()
                        return png(f.name,target)
                except Exception: continue
        except (OSError,ValueError): pass
    return None

def appimage_metadata(cls):
    # Inspect already-mounted AppImages; never execute them for metadata.
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,200}",cls): return None
    for p in PROC.iterdir():
        try:
            if not p.name.isdigit() or p.stat().st_uid!=os.getuid(): continue
            env=dict(x.split(b"=",1) for x in (p/"environ").read_bytes().split(b"\0") if b"=" in x)
            if not env.get(b"APPDIR") or not env.get(b"APPIMAGE"): continue
            mount=Path(os.fsdecode(env[b"APPDIR"])); app=Path(os.fsdecode(env[b"APPIMAGE"]))
            if not app.is_file(): continue
            desktop=mount/f"{cls}.desktop"
            if not desktop.is_file(): desktop=mount/"usr/share/applications"/f"{cls}.desktop"
            if not desktop.is_file(): continue
            cfg=configparser.ConfigParser(interpolation=None); cfg.read(desktop)
            name=cfg["Desktop Entry"]["Name"]
            source=mount/".DirIcon"
            if not source.is_file(): source=mount/f"{cls}.png"
            if not source.is_file(): continue
            # Refuse uncommon paths requiring more complex desktop Exec escaping.
            if any(c in str(app) for c in ('"',chr(92),"$",chr(96),"%","\n","\r")): continue
            icon=png(source,ICONS/f"{cls}.png")
            return name,icon,'"'+str(app)+'"'
        except Exception: continue
    return None

def steam_command(app,config):
    gameid=(app << 32) | 0x02000000 if config else app
    return f"/usr/bin/steam-tessel steam://rungameid/{gameid}"

def standalone_umu_identity(cls, title):
    """Only identify an unambiguous Wine executable with UMU-specific markers.
    Do not reconstruct a launch command from another process's environment.
    """
    if not cls.casefold().endswith(".exe") or not re.fullmatch(r"[A-Za-z0-9_.-]{1,200}", cls):
        return None
    matches = set()
    for p in PROC.iterdir():
        try:
            if not p.name.isdigit() or p.stat().st_uid != os.getuid():
                continue
            if cls.casefold() not in executable_names(p):
                continue
            env = dict(x.split(b"=", 1) for x in (p/"environ").read_bytes().split(b"\0") if b"=" in x)
            # UMU also sets Steam compatibility variables. Require explicit
            # UMU identity and no genuine Steam reaper ancestry.
            if not (env.get(b"UMU_ID") or env.get(b"GAMEID", b"").startswith(b"umu-")):
                continue
            candidates = []
            argv = os.fsdecode((p/"cmdline").read_bytes().split(b"\0", 1)[0])
            if argv[:3].casefold() == "z:\\":
                candidates.append(Path("/" + argv[3:].replace("\\", "/")))
            candidates.extend(q for q in (p/"cwd").iterdir() if q.name.casefold() == cls.casefold())
            for q in candidates:
                if q.is_file() and q.name.casefold() == cls.casefold():
                    matches.add(q.resolve())
        except (OSError, ValueError):
            continue
    if len(matches) != 1:
        return None
    exe = next(iter(matches))
    # Window titles can contain transient or private information; use the
    # executable stem rather than persist a window title as a desktop name.
    name = exe.stem.replace("_", " ").strip()
    if not name or exe.stat().st_size > 512*1024*1024:
        return None
    icon = "application-x-executable"
    try:
        import hashlib
        key = hashlib.sha256(os.fsencode(exe)).hexdigest()[:16]
        target = ICONS/f"umu-{key}.png"
        if target.is_file():
            icon = str(target)
        else:
            with tempfile.NamedTemporaryFile(suffix=".ico") as f:
                f.write(extract(exe.read_bytes())); f.flush()
                icon = png(f.name, target)
    except Exception:
        pass
    # Metadata only: avoid launching a game with the wrong prefix or Proton.
    return name, icon, "/usr/bin/false"

def main():
    parser=argparse.ArgumentParser(description="Generate missing desktop metadata")
    parser.add_argument("--watch",action="store_true")
    parser.add_argument("--refresh-shell",action="store_true",help="Restart Tessel Shell once after adding entries (temporary workaround)")
    parser.add_argument("--helper",default="/usr/lib/tessel/tessel-dock-toplevel")
    args=parser.parse_args()
    games = {}
    next_metadata = 0.0
    retry_after = {}
    while True:
        now = time.monotonic()
        refresh = now >= next_metadata
        if refresh:
            games = metadata()
            next_metadata = now + 60
        existing = installed_classes()
        running = None
        original=set(existing)
        for app,(name,root,config) in (games.items() if refresh else ()):
            if re.match(r"^(Proton(?:\s|$)|Steam Linux Runtime(?:\s|$)|Steamworks Common Redistributables$)",name,re.I): continue
            entry(f"steam_app_{app}",name,steam_icon(app,root,config),
                  steam_command(app,config),existing)
        try:
            _,windows=snapshot(args.helper)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as e:
            if not args.watch:
                raise
            log(f"Window helper temporarily unavailable: {e}")
            time.sleep(10)
            continue
        live_classes = {w.get("app_id", "") for w in windows}
        retry_after = {k:v for k,v in retry_after.items() if k in live_classes}
        for w in windows:
            cls=w.get("app_id","")
            if not cls or cls.casefold() in existing: continue
            if not re.fullmatch(r"[A-Za-z0-9_.-]{1,200}",cls): continue
            if now < retry_after.get(cls, 0):
                continue
            retry_after[cls] = now + 60
            if running is None:
                running = scan_games()
            app=process_class_app(cls,running) if running else None
            if app in games and cls.casefold().endswith(".exe"):
                name,root,config=games[app]
                icon=pe_icon(cls,app,running) or steam_icon(app,root,config)
                entry(cls,name,icon,steam_command(app,config),existing)
            else:
                info=appimage_metadata(cls)
                if not info and app is None:
                    try:
                        info = standalone_umu_identity(cls, w.get("title", ""))
                    except OSError:
                        info = None
                if info: entry(cls,*info,existing)
        if args.refresh_shell and existing != original:
            log("Refreshing Tessel Shell once after metadata changes")
            subprocess.run(["systemctl","--user","restart","tessel-shell.service"],check=True,timeout=20)
        if not args.watch: break
        time.sleep(10)

if __name__=="__main__":
    main()
