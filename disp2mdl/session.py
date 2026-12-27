"""One open map: everything the window needs to draw it, and the workers that bake its skins."""
import json
import os
import re
import struct
import threading
from concurrent.futures import ProcessPoolExecutor

import numpy as np

from . import bake, bsp, content, material, plan

WORKERS = max(2, min(6, (os.cpu_count() or 4) // 2))      # about 0.4 GB each on the largest maps
ATLAS = 2048
DECODED = 200e6             # decoded textures a worker may keep


def display_name(name):
    """maps/surf_x/nature/snow_128_-64_0 (a copy VBSP makes per cube map) -> nature/snow"""
    m = re.match(r"maps/[^/]+/(.+?)(?:_-?\d+){3}$", name)
    return m.group(1) if m else name


def _triangles(tile):
    """Grid triangles on Source's alternating pattern, all wound counter-clockwise from the displacement's front,
    also where the surface folds over itself."""
    n = tile["n"]
    y, x = np.mgrid[:n, :n]
    a = (y * (n + 1) + x).ravel()
    b, c, d = a + 1, a + n + 1, a + n + 2
    even = ((x + y) % 2 == 0).ravel()[:, None]
    return np.concatenate([np.where(even, np.stack([a, b, c], 1), np.stack([a, b, d], 1)),
                           np.where(even, np.stack([b, d, c], 1), np.stack([a, d, c], 1))])


def _pack(sizes):
    """Shelf-pack (w, h) boxes into ATLAS-wide rows -> positions, height."""
    order = sorted(range(len(sizes)), key=lambda i: -sizes[i][1])
    out, x, y, row = [(0, 0)] * len(sizes), 0, 0, 0
    for i in order:
        w, h = sizes[i]
        if x + w > ATLAS:
            x, y, row = 0, y + row, 0
        out[i] = (x, y)
        x, row = x + w, max(row, h)
    return out, max(1, y + row)


def material_info(m):
    layer = lambda l: None if l is None else {"key": l.path, "alpha": l.alpha, "size": list(l.pixels.shape[1::-1])}
    return {"name": m.name, "title": display_name(m.name), "shader": m.shader, "status": m.status, "note": m.note,
            "base": layer(m.base), "base2": layer(m.base2), "modulate": layer(m.modulate), "detail": layer(m.detail),
            "detailScale": list(m.detail_scale), "detailMode": m.detail_mode, "detailStrength": m.detail_strength,
            "seamless": m.seamless, "transform": np.asarray(m.transform).ravel().tolist(),
            "modTransform": np.asarray(m.mod_transform).ravel().tolist(), "tint": [float(c) for c in m.tint],
            "masked": m.mode == "masked", "unlit": m.unlit}


class Scene:
    """Map data shared by the app and by each bake worker."""

    def __init__(self, path, folders=(), say=lambda text: None):
        say("Reading the map")
        self.map = bsp.SourceMap(path)
        self.tiles = self.map.displacements()
        bake.smooth_normals(self.tiles)
        self.exposure = self._exposure()
        say("Finding game files")
        self.content = content.Content(self.map, folders)
        self.materials = material.Materials(self.content, self.map.name)
        self.loaded = {}

    def _exposure(self):
        """HDR-only maps have no fixed brightness: put their bright terrain at full white, within the engine's limits."""
        if not self.map.hdr_only:
            return 1.0
        lum = np.concatenate([t["lightmap"].mean(2).ravel() for t in self.tiles if t["lightmap"] is not None] or [np.ones(1)])
        return float(np.clip(1.0 / max(np.percentile(lum, 95), 1e-3), 0.5, 2.0))

    def material(self, name, reflectivity=(0.5, 0.5, 0.5)):
        if name not in self.loaded:
            self.loaded[name] = self.materials.load(name, reflectivity)
        return self.loaded[name]

    def skin(self, i, width, height, border, light, replacement=None):
        t = self.tiles[i]
        mat = self.material(replacement) if replacement else self.material(t["material"], t["reflectivity"])
        idx, pal = bake.bake(t, mat, width, height, border, light * self.exposure)
        return bytes([mat.mode == "masked", 0, 0, 0]) + pal.tobytes() + idx.tobytes()


_scene = None


def _start_worker(path, folders):
    global _scene
    _scene = Scene(path, folders)


def _bake_job(args):
    skin = _scene.skin(*args)
    layers = {id(l): l for m in _scene.loaded.values() for l in (m.base, m.base2, m.modulate, m.detail) if l is not None}.values()
    if sum(a.nbytes for l in layers for a in l.decoded.values()) > DECODED:
        for l in layers:
            l.decoded.clear()
    return skin


class Session(Scene):
    def __init__(self, path, folders=(), say=lambda text: None):
        super().__init__(path, folders, say)
        self.folders = [str(f) for f in folders]
        tiles = self.tiles
        if not tiles:
            raise bsp.BspError("This map has no displacements, so there is nothing to convert.")
        self.sky = self.map.skybox_flags(tiles)
        self.lo = np.array([t["pos"].reshape(-1, 3).min(0) for t in tiles])
        self.hi = np.array([t["pos"].reshape(-1, 3).max(0) for t in tiles])
        say("Loading textures")
        for t in tiles:
            self.material(t["material"], t["reflectivity"])
        say("Preparing the view")
        self.payload = self._payload()
        os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")      # for the workers: numpy would reserve 0.5 GB in each for threads it never uses
        self.pool = ProcessPoolExecutor(WORKERS, initializer=_start_worker, initargs=(str(path), self.folders))
        self.layers = {}
        for m in self.loaded.values():
            self._remember(m)

    def _remember(self, m):
        for l in (m.base, m.base2, m.modulate, m.detail):
            if l is not None:
                self.layers[l.path] = l

    def describe(self, name):
        m = self.material(name)
        self._remember(m)
        return material_info(m)

    def submit(self, *args):
        return self.pool.submit(_bake_job, args)

    def bake(self, *args):
        return self.submit(*args).result()

    def group(self, left_out, max_tiles, max_extent):
        keep = np.setdiff1d(np.arange(len(self.tiles)), np.asarray(left_out, int))
        out = np.full(len(self.tiles), -1)
        if len(keep):
            out[keep] = plan.group(self.lo[keep], self.hi[keep], max_tiles, max_extent)
        return out.tolist()

    def close(self):
        self.pool.shutdown(wait=False, cancel_futures=True)

    def _payload(self):
        """[json length][json][arrays], each array 4-byte aligned and listed in json["arrays"]."""
        tiles = self.tiles
        names = list(dict.fromkeys(t["material"] for t in tiles))
        self.material_index = [names.index(t["material"]) for t in tiles]
        start = np.cumsum([0] + [(t["n"] + 1) ** 2 for t in tiles])
        verts = np.concatenate([np.concatenate([t["pos"], t["alpha"][..., None]], 2).reshape(-1, 4) for t in tiles])
        normals = np.concatenate([np.concatenate([t["normals"], np.zeros(t["alpha"].shape + (1,))], 2).reshape(-1, 4)
                                  for t in tiles])
        lms = [t["lightmap"] if t["lightmap"] is not None else np.ones((1, 1, 3), np.float32) for t in tiles]
        at, height = _pack([l.shape[1::-1] for l in lms])
        atlas = np.zeros((height, ATLAS, 4), np.float32)
        for (x, y), l in zip(at, lms):
            atlas[y:y + l.shape[0], x:x + l.shape[1], :3] = l
        order = sorted(range(len(tiles)), key=lambda i: names.index(tiles[i]["material"]))
        index, first, count, total = [], [0] * len(tiles), [0] * len(tiles), 0
        for i in order:
            t = _triangles(tiles[i]) + start[i]
            first[i], count[i] = total, t.size
            total += t.size
            index.append(t.reshape(-1))
        wp, wl, wr, wi = self.map.brush_mesh()
        shade = bake.encode(wr) * bake.light_factor(wl * self.exposure) if len(wp) else wr
        world = np.zeros((len(wp), 4), np.uint8)
        world[:, :3] = np.clip(shade * 255, 0, 255)
        arrays = {"verts": verts.astype("<f4"), "normals": normals.astype("<f4"), "index": np.concatenate(index).astype("<u4"),
                  "lightmap": atlas.astype("<f2"), "worldPos": wp.astype("<f4"), "worldColor": world, "worldIndex": wi}
        spawns = [e for e in self.map.entities if e.get("classname", "").startswith("info_player") and "origin" in e]
        head = {
            "name": self.map.name, "path": str(self.map.path), "game": self.content.home.title if self.content.home else None,
            "version": self.map.version, "hdrOnly": self.map.hdr_only, "exposure": self.exposure,
            "lightmapSize": [ATLAS, height],
            "spawns": [[*bsp.vec(e["origin"]).tolist(), bsp.vec(e.get("angles", ""))[1]] for e in spawns[:64]],
            "materials": [material_info(self.loaded[n]) for n in names],
            "tiles": [{"face": t["face"], "n": t["n"], "mat": names.index(t["material"]), "start": int(start[i]),
                       "first": first[i], "count": count[i], "len": [round(t["len_x"], 2), round(t["len_y"], 2)],
                       "lm": [*at[i], *lms[i].shape[1::-1]], "lit": t["lightmap"] is not None,
                       "uv": (t["tex_uv"][[0, 0, -1, -1], [0, -1, 0, -1]] / t["tex_size"]
                              - np.floor((t["tex_uv"] / t["tex_size"]).min((0, 1)))).ravel().tolist(),
                       "sky": bool(self.sky[i]), "styles": t["styles"],
                       "lo": np.round(self.lo[i], 1).tolist(), "hi": np.round(self.hi[i], 1).tolist(),
                       "normal": np.round(t["normal"], 4).tolist()} for i, t in enumerate(tiles)],
            "arrays": {}}
        blob, offset = [], 0
        for k, a in arrays.items():
            raw = a.tobytes()
            raw += b"\0" * (-len(raw) % 4)
            head["arrays"][k] = [offset, len(raw)]
            offset += len(raw)
            blob.append(raw)
        text = json.dumps(head, separators=(",", ":")).encode()
        text += b" " * (-len(text) % 4)
        return struct.pack("<I", len(text)) + text + b"".join(blob)
