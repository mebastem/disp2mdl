"""Exports the open map: bakes every skin, writes the models, and lists them as entities for the GoldSrc map."""
import re
import shutil
import tempfile
import threading
import time
from concurrent.futures import as_completed
from pathlib import Path

import numpy as np

from . import bsp, content, mdl, plan, seal

PROBE = "lprobe_HIDDEN"         # the texture on the light probe under each model, so lighting tools can find it
ENTITIES = {
    "remec": [("classname", "remec_lit_model"), ("entity", "env_sprite"), ("spawnflags", "1"), ("texture", PROBE)],
    "sprite": [("classname", "env_sprite"), ("spawnflags", "0"), ("rendermode", "0"), ("renderamt", "255"), ("framerate", "0"), ("scale", "1")],
}


class ExportError(Exception):
    pass


class Cancelled(Exception):
    pass


class Taken(Exception):
    """Files that disp2mdl didn't write are in the way."""

    def __init__(self, files):
        self.files = files


def clean_name(s):
    return re.sub(r"[^a-z0-9_-]+", "_", s.lower()).strip("_")[:32] or "map"


def goldsrc_games():
    """Installed Half-Life mods a model can be copied into, Counter-Strike first."""
    out = []
    for lib in content.steam_libraries():
        for info in sorted((lib / "steamapps/common/Half-Life").glob("*/liblist.gam")):
            title = re.search(r'^\s*game\s+"([^"]+)"', info.read_text("latin-1"), re.M)
            out.append({"path": str(info.parent), "title": title.group(1) if title else info.parent.name})
    return sorted(out, key=lambda g: Path(g["path"]).name != "cstrike")


# ------------------------------------------------------------------ geometry
# The engine shades every model from above by its normals, on top of the light baked into the skins, and ignores the
# fullbright flag for this: walls came out 30% too dark and ceilings almost black. Facing straight up means full light.
UP = (0.0, 0.0, 1.0)


class Origins:
    """Finds where a model's entity can stand: in the open, inside the sealed map. Anywhere else the map would leak."""
    AROUND = np.array([(0, 0, 0), (0, 0, 9), (0, 0, -10), (9, 9, 0), (-9, -9, 0), (9, -9, 0), (-9, 9, 0)])   # room for a light probe

    def __init__(self, source_map):
        self.map = source_map
        self.spawns = np.array([bsp.vec(e["origin"]) + (0, 0, 40) for e in source_map.entities
                                if e.get("classname", "").startswith("info_player") and "origin" in e]).reshape(-1, 3)

    def open(self, points):
        leaf = self.map.leaf_of((points[:, None] + self.AROUND).reshape(-1, 3)).reshape(len(points), -1)
        ok = ((leaf["cluster"] >= 0) & (leaf["contents"] & 1 == 0)).all(1)
        some = np.flatnonzero(ok)
        if len(some):
            ok[some] = ~self.map.in_brush((points[some, None] + self.AROUND).reshape(-1, 3)).reshape(len(some), -1).any(1)
        return ok

    def find(self, shapes, normals):
        """-> (whole-number origin, True when it is a safe place). The open spot closest to the middle of the terrain."""
        p = np.concatenate([s.reshape(-1, 3) for s in shapes])
        n = np.repeat(normals, [s.shape[0] * s.shape[1] for s in shapes], 0)
        middle = p.mean(0)
        away = ((p - middle) ** 2).sum(1)
        spots = np.concatenate([p + n * d for d in (12, 32, 64)])
        spots = np.round(spots[np.argsort(np.concatenate([away + d * d for d in (12, 32, 64)]), kind="stable")])
        if len(self.spawns):
            spots = np.concatenate([spots, np.round(self.spawns[np.argsort(((self.spawns - middle) ** 2).sum(1))])])
        k, step = 0, 32                                         # the first few are nearly always enough
        while k < len(spots):
            ok = self.open(spots[k:k + step])
            if ok.any():
                return spots[k + ok.argmax()].astype(int), True
            k, step = k + step, min(step * 2, 512)
        return np.round(middle).astype(int), False


def model(name, ids, tiles, shapes, sizes, skin, origin):
    """One model file from the displacements in ids. skin(i) gives what session.Scene.skin returns. -> (bytes, triangles)"""
    middles = np.array([tiles[i]["pos"].reshape(-1, 3).mean(0) for i in ids])
    axis = int(np.argmax(np.ptp(middles, axis=0)))
    skins, parts, room = [], [], 0
    for j, i in enumerate(ids):
        raw = skin(i)
        skins.append((("{" if raw[0] else "") + f"t{j:02d}.bmp", bool(raw[0]), *sizes[i], bytes(raw[772:]), bytes(raw[4:772])))
    for j in np.argsort(middles[:, axis], kind="stable"):
        i = ids[j]
        pos, extra = shapes[i]
        s = mdl.surface(pos - origin, {k: v - origin for k, v in extra.items()}, *sizes[i])
        if not parts or room + len(s[0]) > plan.MAX_VERTS:
            parts.append([])
            room = 0
        parts[-1].append((s, UP, int(j)))
        room += len(s[0])
    return mdl.build(name, parts, skins)


def entity_file(folder, origins, kind):
    """A map with nothing but the models in it, to open next to the port and copy across."""
    out = ["// Game: Half-Life", "// Format: Valve", "// entity 0", "{", '"classname" "worldspawn"', '"mapversion" "220"', "}"]
    for k, (name, o) in enumerate(origins):
        keys = ENTITIES[kind][:1] + [("model", f"models/{folder}/{name}"), ("origin", "%d %d %d" % tuple(o)), ("angles", "0 0 0")] + ENTITIES[kind][1:]
        out += [f"// entity {k + 1}", "{", *(f'"{a}" "{b}"' for a, b in keys), "}"]
    return "\n".join(out) + "\n"


# ------------------------------------------------------------------ files
class Shelf:
    """Puts files in place. Remembers what it wrote, so only its own files are ever replaced without asking."""

    def __init__(self, record, save):
        self.record, self.save = record, save           # {path: [size, modified]}

    def mine(self, path):
        st = path.stat()
        return self.record.get(str(path)) == [st.st_size, st.st_mtime_ns]

    def taken(self, paths):
        return [p for p in paths if p.exists() and not self.mine(p)]

    def put(self, source, target, attic):
        """Copy source to target. Somebody else's file moves to the attic folder first."""
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() and not self.mine(target):
            attic.mkdir(parents=True, exist_ok=True)
            shutil.move(target, attic / target.name)
        part = target.with_name(target.name + ".part")
        try:
            shutil.copyfile(source, part)
            part.replace(target)
        except PermissionError as e:
            raise PermissionError(e.errno, e.strerror, str(target)) from e
        finally:
            part.unlink(missing_ok=True)
        st = target.stat()
        self.record[str(target)] = [st.st_size, st.st_mtime_ns]
        self.save(self.record)

    def tidy(self, folder, keep):
        """Remove models of an earlier, larger export."""
        for p in folder.glob("disp*.mdl"):
            if p not in keep and self.mine(p):
                p.unlink()
                self.record.pop(str(p), None)
        self.save(self.record)


class Job(threading.Thread):
    """o: folder, name, entity (remec or sprite), game (a mod folder or None), replace, and the edit: sizes, leftOut,
    maxTiles, maxExtent, light, materials (one replacement name or None per material)."""

    def __init__(self, session, o, shelf):
        super().__init__(daemon=True)
        self.s, self.o, self.shelf = session, o, shelf
        self.state = {"stage": "Planning the models", "done": 0, "total": 0, "busy": True, "error": None, "cancelled": False, "result": None}
        self.stop = threading.Event()
        self.name_ = clean_name(o["name"])
        self.groups = session.group(o["leftOut"], o["maxTiles"], o["maxExtent"])
        count = max(self.groups) + 1
        if not count:
            raise ExportError("Every displacement is left out, so there is nothing to export.")
        digits = max(2, len(str(count - 1)))
        self.files = [f"disp{k:0{digits}d}.mdl" for k in range(count)]
        self.root = Path(o["folder"]).expanduser()
        if not self.root.is_absolute():
            raise ExportError("Choose a folder to export to.")
        self.places = [self.root / "models" / self.name_]
        if o.get("game"):
            self.places.append(Path(o["game"]) / "models" / self.name_)
        self.map_file = self.root / f"{self.name_}_displacements.map"
        self.wad = self.root / "lprobe.wad" if o["entity"] == "remec" else None
        targets = [p / f for p in self.places for f in self.files] + [self.map_file] + ([self.wad] if self.wad else [])
        taken = shelf.taken(targets)
        if taken and not o.get("replace"):
            raise Taken(taken)

    def check(self):
        if self.stop.is_set():
            raise Cancelled

    def run(self):
        try:
            self.state["result"] = self.work()
        except Cancelled:
            self.state["cancelled"] = True
        except (ExportError, mdl.ModelError) as e:
            self.state["error"] = str(e)
        except PermissionError as e:
            self.state["error"] = f"{e.filename} can't be written. If the game or the map editor is open, close it and export again."
        except FileExistsError as e:
            self.state["error"] = f"{e.filename} is a file, so it can't be the export folder."
        except OSError as e:
            self.state["error"] = f"{e.filename or 'A file'} can't be written: {e.strerror}."
        except Exception as e:
            import logging
            logging.getLogger("disp2mdl").exception("export failed")
            self.state["error"] = f"The export stopped because of a problem in the app ({type(e).__name__}: {e})."
        self.state["busy"] = False

    def work(self):
        s, o, state, began = self.s, self.o, self.state, time.time()
        keep = [i for i, g in enumerate(self.groups) if g >= 0]
        members = [[] for _ in self.files]
        for i in keep:
            members[self.groups[i]].append(i)
        shapes = dict(zip(keep, seal.seal([s.tiles[i] for i in keep])))
        spots, origins = Origins(s.map), []
        state["total"] = len(members)
        for ids in members:
            self.check()
            state["done"] = len(origins)
            origins.append(spots.find([shapes[i][0] for i in ids], [s.tiles[i]["normal"] for i in ids]))
        state.update(stage="Baking skins", done=0, total=len(keep))
        jobs = {s.submit(i, *o["sizes"][i], 8, o["light"], o["materials"][s.material_index[i]]): i
                for i in sorted(keep, key=lambda i: s.material_index[i])}        # same textures together
        skins, triangles, size = {}, 0, 0
        waiting = [len(ids) for ids in members]
        attic = self.root / time.strftime("replaced %Y-%m-%d %H.%M.%S")
        self.root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="disp2mdl_") as tmp:
            try:
                for f in as_completed(jobs):
                    self.check()
                    i = jobs[f]
                    skins[i] = f.result()
                    state["done"] += 1
                    k = self.groups[i]
                    waiting[k] -= 1
                    if not waiting[k]:                          # last skin of this model: write it and free its skins
                        raw, n = model(self.files[k], members[k], s.tiles, shapes, o["sizes"], skins.pop, origins[k][0])
                        (Path(tmp) / self.files[k]).write_bytes(raw)
                        triangles += n
                        size += len(raw)
            finally:
                for f in jobs:
                    f.cancel()
            state["stage"] = "Saving the files"
            text = Path(tmp) / "entities.map"
            text.write_text(entity_file(self.name_, [(f, at) for f, (at, _) in zip(self.files, origins)], o["entity"]), "ascii", newline="\n")
            self.check()
            for n, place in enumerate(self.places):
                for f in self.files:
                    self.shelf.put(Path(tmp) / f, place / f, attic / ("game" if n else "") / "models" / self.name_)
                self.shelf.tidy(place, {place / f for f in self.files})
            self.shelf.put(text, self.map_file, attic)
            if self.wad:
                self.shelf.put(Path(__file__).parent / "lprobe.wad", self.wad, attic)
        return {"models": len(self.files), "skins": len(keep), "triangles": triangles, "bytes": size, "seconds": round(time.time() - began, 1),
                "folder": str(self.root), "map": self.map_file.name, "game": str(self.places[1]) if len(self.places) > 1 else None,
                "wad": self.wad.name if self.wad else None, "replaced": str(attic) if attic.exists() else None,
                "unsafe": [f for f, (_, ok) in zip(self.files, origins) if not ok]}
