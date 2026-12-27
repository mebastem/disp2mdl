"""Finds game files the way Source does: inside the map first, then the map's own game, then every other
Source game installed on this PC. Nothing has to be extracted beforehand."""
import re
import struct
import threading
from pathlib import Path

try:
    import winreg
except ImportError:                 # not Windows
    winreg = None


# ---------------------------------------------------------------- KeyValues
_TOKEN = re.compile(r'"([^"\n]*)"?|//[^\n]*|([{}])|\[[$!][^\]\n]*\]|([^\s{}"]+)|(\n)')


def keyvalues(text):
    """Forgiving Valve KeyValues parser -> nested [(key, value or list)]. Survives missing quotes and values,
    which are common in custom materials."""
    tokens, line = [], 0
    for m in _TOKEN.finditer(text):
        if m.group(4):
            line += 1
        elif m.group(2):
            tokens.append((m.group(2), True, line))
        elif m.group(1) is not None:
            tokens.append((m.group(1), False, line))
        elif m.group(3) is not None:
            tokens.append((m.group(3), False, line))
    pos = 0

    def block():
        nonlocal pos
        out = []
        while pos < len(tokens):
            key, brace, ln = tokens[pos]
            pos += 1
            if brace:
                if key == "}":
                    return out
                continue
            if pos < len(tokens) and tokens[pos][0] == "{" and tokens[pos][1]:
                pos += 1
                out.append((key.lower(), block()))
            elif pos < len(tokens) and not tokens[pos][1] and tokens[pos][2] == ln:
                out.append((key.lower(), tokens[pos][0]))
                pos += 1
            else:
                out.append((key.lower(), ""))
        return out
    return block()


def child(node, key, default=None):
    return next((v for k, v in node if k == key), default)


# ---------------------------------------------------------------- mounts
class Vpk:
    """Only the materials folder is indexed."""
    _cache, _lock = {}, threading.Lock()

    @classmethod
    def open(cls, path):
        key = str(path).lower()
        with cls._lock:
            if key not in cls._cache:
                cls._cache[key] = cls(path)
            return cls._cache[key]

    def __init__(self, path):
        self.path, self.base = Path(path), str(path)[:-len("_dir.vpk")]
        self.entries = {}
        with open(path, "rb") as f:
            sig, version, tree_size = struct.unpack("<3I", f.read(12))
            if sig != 0x55AA1234:
                raise ValueError("not a VPK")
            if version == 2:
                f.read(16)
            start = f.tell()
            tree = f.read(tree_size)
        self.data_start = start + tree_size
        p, unpack = 0, struct.Struct("<IHHIIH").unpack_from

        def text():
            nonlocal p
            e = tree.index(b"\0", p)
            s, p = tree[p:e], e + 1
            return s

        while ext := text():
            while folder := text():
                keep = folder[:9].lower() == b"materials"
                while name := text():
                    _, preload, arc, off, n, _ = unpack(tree, p)
                    p += 18 + preload
                    if keep:
                        full = b"%s/%s.%s" % (folder, name, ext)
                        self.entries[full.lower().decode("latin-1")] = (arc, off, n, tree[p - preload:p])

    def read(self, rel):
        hit = self.entries.get(rel)
        if hit is None:
            return None
        arc, off, n, pre = hit
        if not n:
            return pre
        path, off = (self.path, self.data_start + off) if arc == 0x7FFF else (f"{self.base}_{arc:03d}.vpk", off)
        try:
            with open(path, "rb") as f:
                f.seek(off)
                return pre + f.read(n)
        except OSError:
            return None

    def names(self):
        return self.entries


class Folder:
    def __init__(self, path):
        self.path = Path(path)

    def read(self, rel):
        try:
            return (self.path / rel).read_bytes()
        except OSError:
            return None

    def names(self):
        root = self.path / "materials"
        return (str(p.relative_to(self.path)).replace("\\", "/").lower() for p in root.rglob("*.vmt")) \
            if root.is_dir() else ()


class Pak:
    def __init__(self, zf):
        self.zf, self.lock = zf, threading.Lock()
        self.index = {n.lower().replace("\\", "/"): n for n in zf.namelist()}

    def read(self, rel):
        name = self.index.get(rel)
        if name is None:
            return None
        try:
            with self.lock:
                return self.zf.read(name)
        except Exception:           # damaged or unusually compressed entry: fall through to the game files
            return None

    def names(self):
        return self.index


# ---------------------------------------------------------------- installed games
class Game:
    def __init__(self, folder):
        self.folder = Path(folder)
        info = keyvalues((self.folder / "gameinfo.txt").read_text("utf-8", "replace"))
        self.info = child(info, "gameinfo", [])
        self.info = self.info if isinstance(self.info, list) else []
        self.title = child(self.info, "game") or self.folder.name
        self._mounts = None

    def mounts(self):
        if self._mounts is None:
            root, seen, out = self.folder.parent, set(), []
            paths = child(child(self.info, "filesystem", []), "searchpaths", [])
            values = [v for k, v in paths if isinstance(v, str) and k != "gamebin"] + ["|gameinfo_path|."]
            for v in values:
                v = v.replace("\\", "/").lower()
                v = v.replace("|gameinfo_path|", str(self.folder) + "/").replace("|all_source_engine_paths|", f"{root}/")
                p = Path(v) if Path(v).is_absolute() else root / v
                found = sorted(p.parent.iterdir()) if p.name == "*" and p.parent.is_dir() else [p]
                for q in found:
                    self._mount(q, seen, out)
            self._mounts = out
        return self._mounts

    def _mount(self, p, seen, out):
        files = []
        if p.suffix.lower() == ".vpk":
            files = [p if p.name.lower().endswith("_dir.vpk") else p.with_name(p.stem + "_dir.vpk")]
        elif p.is_dir():
            files = [p / "pak01_dir.vpk", p]
        for f in files:
            key = str(f.resolve()).lower() if f.exists() else None
            if key is None or key in seen:
                continue
            seen.add(key)
            try:
                out.append(Folder(f) if f.is_dir() else Vpk.open(f))
            except (OSError, ValueError, struct.error):
                pass


def steam_libraries():
    roots = []
    if winreg:
        for hive, key, value in ((winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
                                 (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath")):
            try:
                with winreg.OpenKey(hive, key) as k:
                    roots.append(Path(winreg.QueryValueEx(k, value)[0]))
            except OSError:
                pass
    roots.append(Path.home() / ".steam/steam")
    out = {}
    for r in roots:
        vdf = r / "steamapps/libraryfolders.vdf"
        if vdf.is_file():
            out[str(r.resolve()).lower()] = r
            for p in re.findall(r'"path"\s+"([^"]+)"', vdf.read_text("utf-8", "replace")):
                p = Path(p.replace("\\\\", "\\"))
                if p.is_dir():
                    out[str(p.resolve()).lower()] = p
    return list(out.values())


_games = None


def installed_games():
    global _games
    if _games is None:
        _games = []
        for lib in steam_libraries():
            for pattern in ("steamapps/common/*/*/gameinfo.txt", "steamapps/sourcemods/*/gameinfo.txt"):
                for info in sorted(lib.glob(pattern)):
                    try:
                        _games.append(Game(info.parent))
                    except OSError:
                        pass
    return _games


def game_of(path):
    """The game a map file belongs to: the nearest parent folder with a gameinfo.txt."""
    for parent in Path(path).resolve().parents:
        for g in installed_games():
            if g.folder.resolve() == parent:
                return g
        if (parent / "gameinfo.txt").is_file():
            return Game(parent)
    return None


class Content:
    def __init__(self, source_map, folders=()):
        pak = source_map.pakfile()
        self.home = game_of(source_map.path)
        self.mounts = ([Pak(pak)] if pak else []) + [Folder(f) for f in folders]
        games = ([self.home] if self.home else []) + [g for g in installed_games()
                                                      if not self.home or g.folder != self.home.folder]
        self.games = games
        for g in games:
            self.mounts += g.mounts()
        self._names = None

    def read(self, rel):
        rel = re.sub("/+", "/", rel.lower().replace("\\", "/")).lstrip("/")
        for m in self.mounts:
            data = m.read(rel)
            if data is not None:
                return data
        return None

    def search(self, text, limit=60):
        """Material names containing every word of text."""
        if self._names is None:
            names = {n[10:-4] for m in self.mounts for n in m.names() if n.startswith("materials/") and n.endswith(".vmt")}
            self._names = sorted(names)
        words = text.lower().split()
        hits = [n for n in self._names if all(w in n for w in words)]
        hits.sort(key=lambda n: (words[0] not in n.rsplit("/", 1)[-1] if words else 0, len(n)))
        return hits[:limit]
