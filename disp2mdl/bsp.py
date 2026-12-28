"""Source BSP reader: displacements, brush faces, lightmaps and the packed files, for any map.

Reads VBSP 19-21 (HL2, CS:S, DoD:S, TF2, HL2DM, L4D, Portal, CS:GO) including LZMA-compressed lumps
and the Left 4 Dead 2 header order. Anything it cannot read raises BspError with a plain reason.
"""
import io
import lzma
import re
import struct
import zipfile
from pathlib import Path

import numpy as np

ENTITIES, PLANES, TEXDATA, VERTEXES, NODES, TEXINFO, FACES, LIGHTING = 0, 1, 2, 3, 5, 6, 7, 8
LEAFS, EDGES, SURFEDGES, MODELS, DISPINFO, DISP_VERTS = 10, 12, 13, 14, 26, 33
PAKFILE, TEXDATA_STRINGS, TEXDATA_TABLE, LIGHTING_HDR, FACES_HDR = 40, 43, 44, 53, 58

SURF_SKY2D, SURF_SKY, SURF_TRIGGER, SURF_NODRAW = 0x2, 0x4, 0x40, 0x80
SURF_HINT, SURF_SKIP, SURF_NOLIGHT, SURF_BUMPLIGHT = 0x100, 0x200, 0x400, 0x800
SURF_HIDDEN = SURF_SKY2D | SURF_SKY | SURF_TRIGGER | SURF_NODRAW | SURF_HINT | SURF_SKIP

DISPINFO_SIZE = 176
FACE = np.dtype([("plane", "<u2"), ("side", "u1"), ("onnode", "u1"), ("firstedge", "<i4"), ("numedges", "<i2"),
                 ("texinfo", "<i2"), ("dispinfo", "<i2"), ("fog", "<i2"), ("styles", "u1", 4), ("lightofs", "<i4"),
                 ("area", "<f4"), ("lm_mins", "<i4", 2), ("lm_size", "<i4", 2), ("orig", "<i4"), ("prims", "<u2"),
                 ("firstprim", "<u2"), ("smooth", "<u4")])
TEXINFO_T = np.dtype([("tex", "<f4", (2, 4)), ("lm", "<f4", (2, 4)), ("flags", "<i4"), ("texdata", "<i4")])
MODEL_T = np.dtype([("mins", "<f4", 3), ("maxs", "<f4", 3), ("origin", "<f4", 3), ("head", "<i4"),
                    ("firstface", "<i4"), ("numfaces", "<i4")])


class BspError(Exception):
    pass


class _Window(io.RawIOBase):
    """Part of the map's bytes as a file, without a second copy (packed files can be hundreds of megabytes)."""

    def __init__(self, data, start, size):
        self.view, self.at = memoryview(data)[start:start + size], 0

    def readable(self):
        return True

    def seekable(self):
        return True

    def seek(self, to, whence=0):
        self.at = max(0, to + (0, self.at, len(self.view))[whence])
        return self.at

    def tell(self):
        return self.at

    def readinto(self, out):
        part = self.view[self.at:self.at + len(out)]
        out[:len(part)] = part
        self.at += len(part)
        return len(part)


def _lzma(data):
    if data[:4] != b"LZMA":
        return data
    actual, packed = struct.unpack_from("<II", data, 4)
    head = data[12:17] + struct.pack("<Q", actual)
    return lzma.LZMADecompressor(format=lzma.FORMAT_ALONE).decompress(head + data[17:17 + packed])[:actual]


def _header(head, size):
    """[(offset, length)] * 64, whatever the field order (Left 4 Dead 2 stores version first)."""
    if len(head) < 1036:
        raise BspError("This file is too small to be a Source map.")
    ident, version = struct.unpack_from("<4si", head, 0)
    if ident != b"VBSP":
        raise BspError("This is a GoldSrc or Quake map, not a Source map." if ident[:1] in (b"\x1e", b"\x1d")
                       else "This file is not a Source map.")
    if not 19 <= version <= 21:
        raise BspError(f"Map format {version} isn't supported yet. Formats 19 to 21 are.")
    raw = [struct.unpack_from("<4i", head, 8 + 16 * i) for i in range(64)]
    for a, b in ((0, 1), (1, 2)):
        lumps = [(r[a], r[b]) for r in raw]
        if all(n == 0 or (o >= 1036 and n > 0 and o + n <= size) for o, n in lumps) and lumps[ENTITIES][1]:
            return version, lumps
    raise BspError("The map file is damaged or incomplete.")


def count_displacements(path):
    """Number of displacements, from the header alone (fast enough to list every installed map)."""
    path = Path(path)
    with open(path, "rb") as f:
        _, lumps = _header(f.read(1036), path.stat().st_size)
        off, n = lumps[DISPINFO]
        if n >= 16:
            f.seek(off)
            h = f.read(8)
            if h[:4] == b"LZMA":
                n = struct.unpack_from("<I", h, 4)[0]
    return n // DISPINFO_SIZE


def parse_entities(text):
    return [dict((k.lower(), v) for k, v in re.findall(r'"([^"\n]*)"\s+"([^"\n]*)"', block))
            for block in re.findall(r"\{([^{}]*)\}", text)]


def vec(s, default=(0.0, 0.0, 0.0)):
    try:
        v = [float(x) for x in s.split()[:3]]
        return np.array(v if len(v) == 3 else default)
    except (AttributeError, ValueError):
        return np.array(default)


class SourceMap:
    def __init__(self, path):
        self.path = Path(path)
        self.name = self.path.stem.lower()
        self.data = self.path.read_bytes()
        self.version, self.lumps = _header(self.data[:1036], len(self.data))
        self.vertexes = self._array(VERTEXES, np.dtype(("<f4", 3))).astype(np.float64)
        self.edges = self._array(EDGES, np.dtype(("<u2", 2)))
        self.surfedges = self._array(SURFEDGES, np.dtype("<i4"))
        self.texinfo = self._array(TEXINFO, TEXINFO_T)
        self.lighting = self.lump(LIGHTING)
        self.hdr_only = False
        self.faces = self._array(FACES, FACE)
        if not len(self.lighting):
            hdr = self.lump(LIGHTING_HDR)
            if len(hdr):
                self.hdr_only, self.lighting = True, hdr
                faces = self._array(FACES_HDR, FACE)
                if len(faces) == len(self.faces) or not len(self.faces):
                    self.faces = faces
        self.lighting = np.frombuffer(self.lighting, np.uint8)
        self._materials()
        raw = self.lump(DISPINFO)
        if len(raw) % DISPINFO_SIZE:
            raise BspError("This game stores displacements in a layout that isn't supported yet.")
        self.dispinfo = [struct.unpack_from("<3f3i", raw, i * DISPINFO_SIZE) for i in range(len(raw) // DISPINFO_SIZE)]
        self.disp_verts = self._array(DISP_VERTS, np.dtype(("<f4", 5)))
        self.entities = parse_entities(self.lump(ENTITIES).split(b"\0")[0].decode("latin-1"))
        self.models = self._array(MODELS, MODEL_T)

    def lump(self, i):
        off, n = self.lumps[i]
        return _lzma(self.data[off:off + n])

    def _array(self, i, dtype):
        raw = self.lump(i)
        return np.frombuffer(raw, dtype, count=len(raw) // dtype.itemsize)

    def _materials(self):
        td = self.lump(TEXDATA)
        strings, table = self.lump(TEXDATA_STRINGS), self._array(TEXDATA_TABLE, np.dtype("<i4"))
        self.texdata = []
        for i in range(len(td) // 32):
            refl = struct.unpack_from("<3f", td, i * 32)
            name, w, h = struct.unpack_from("<3i", td, i * 32 + 12)
            o = table[name]
            s = strings[o:strings.index(b"\0", o)].decode("latin-1").lower().replace("\\", "/")
            self.texdata.append((s, max(w, 1), max(h, 1), refl))

    def pakfile(self):
        off, n = self.lumps[PAKFILE]
        try:
            return zipfile.ZipFile(_Window(self.data, off, n))
        except zipfile.BadZipFile:
            return None

    # ------------------------------------------------------------------ geometry
    def face_points(self, face):
        se = self.surfedges[face["firstedge"]:face["firstedge"] + face["numedges"]]
        return self.vertexes[self.edges[np.abs(se), (se < 0).astype(int)]]

    def _lightmap(self, face):
        """First light style, flat (non-bump) layer, linear RGB, or None for unlit faces."""
        ofs, (w, h) = int(face["lightofs"]), face["lm_size"] + 1
        if ofs < 0 or face["styles"][0] == 255 or ofs + w * h * 4 > len(self.lighting):
            return None
        raw = self.lighting[ofs:ofs + w * h * 4].reshape(h, w, 4)
        return raw[..., :3] * np.exp2(raw[..., 3].astype(np.int8).astype(np.float32))[..., None] / 255.0

    def displacements(self):
        """One dict per drawn displacement. Grids are [y, x]; row 0 starts at the displacement's start corner."""
        out = []
        for i in np.flatnonzero(self.faces["dispinfo"] >= 0):
            f = self.faces[i]
            if f["dispinfo"] >= len(self.dispinfo) or f["numedges"] != 4:
                continue
            ti = self.texinfo[f["texinfo"]]
            if ti["flags"] & SURF_HIDDEN:
                continue
            sx, sy, sz, vstart, _, power = self.dispinfo[f["dispinfo"]]
            n = 1 << power
            raw = self.disp_verts[vstart:vstart + (n + 1) ** 2]
            if not 1 <= power <= 4 or len(raw) < (n + 1) ** 2:
                continue
            quad = self.face_points(f)
            normal = -sum(np.cross(quad[k], quad[(k + 1) % 4]) for k in range(4))
            length = np.linalg.norm(normal)
            if length < 1e-6:
                continue
            k = int(np.argmin(((quad - (sx, sy, sz)) ** 2).sum(1)))
            quad = np.roll(quad, -k, axis=0)
            t = np.linspace(0, 1, n + 1)
            a = quad[0] + (quad[1] - quad[0]) * t[:, None]
            b = quad[3] + (quad[2] - quad[3]) * t[:, None]
            base = a[:, None] + (b - a)[:, None] * t[None, :, None]
            dv = raw.reshape(n + 1, n + 1, 5).astype(np.float64)
            pos = base + dv[..., :3] * dv[..., 3:4]
            name, tw, th, refl = self.texdata[ti["texdata"]]
            tv = ti["tex"].astype(np.float64)
            out.append({
                "face": int(i), "n": n, "power": power, "pos": pos, "base": base, "normal": normal / length,
                "alpha": np.clip(dv[..., 4] / 255.0, 0, 1), "material": name, "tex_size": (tw, th),
                "tex_uv": base @ tv[:, :3].T + tv[:, 3], "lightmap": self._lightmap(f), "reflectivity": refl,
                "styles": int((f["styles"] != 255).sum()), "nolight": bool(ti["flags"] & SURF_NOLIGHT),
                "len_x": float(np.linalg.norm(np.diff(pos, axis=1), axis=2).sum(1).max()),
                "len_y": float(np.linalg.norm(np.diff(pos, axis=0), axis=2).sum(0).max()),
            })
        return out

    def brush_mesh(self):
        """Every visible brush face as flat-coloured, vertex-lit triangles, for context around the terrain.
        Returns positions (V,3) float32, linear light (V,3), base colour (V,3) linear, indices (T*3)."""
        faces = self.faces
        offset = np.zeros((len(faces), 3))
        shown = np.zeros(len(faces), bool)
        if len(self.models):
            m = self.models[0]
            shown[m["firstface"]:m["firstface"] + m["numfaces"]] = True
        for e in self.entities:
            ref = e.get("model", "")
            if ref[:1] == "*" and ref[1:].isdigit() and int(ref[1:]) < len(self.models) \
                    and not e.get("classname", "").startswith("trigger_") and e.get("rendermode") != "10":
                m = self.models[int(ref[1:])]
                part = slice(m["firstface"], m["firstface"] + m["numfaces"])
                shown[part] = True
                offset[part] = vec(e.get("origin"))
        ti = self.texinfo[np.clip(faces["texinfo"], 0, None)]
        shown &= (faces["dispinfo"] < 0) & (faces["numedges"] >= 3) & (faces["texinfo"] >= 0)
        shown &= (ti["flags"] & SURF_HIDDEN) == 0
        tools = np.array([t[0].startswith("tools/") for t in self.texdata] or [False])
        shown &= ~tools[np.clip(ti["texdata"], 0, len(tools) - 1)]
        idx = np.flatnonzero(shown)
        f, ti = faces[idx], ti[idx]
        ne = f["numedges"].astype(np.int64)
        total = int(ne.sum())
        if not total:
            return np.zeros((0, 3), "f4"), np.zeros((0, 3), "f4"), np.zeros((0, 3), "f4"), np.zeros(0, "u4")
        start = np.concatenate([[0], np.cumsum(ne)[:-1]])
        owner = np.repeat(np.arange(len(idx)), ne)
        local = np.arange(total) - start[owner]
        se = self.surfedges[f["firstedge"][owner] + local]
        p = self.vertexes[self.edges[np.abs(se), (se < 0).astype(int)]]
        # light at each vertex, straight from the luxel under it
        lv = ti["lm"][owner].astype(np.float64)
        st = np.einsum("vij,vj->vi", lv[:, :, :3], p) + lv[:, :, 3] - f["lm_mins"][owner]
        size = f["lm_size"][owner]
        st = np.clip(np.round(st), 0, size).astype(np.int64)
        ofs = f["lightofs"][owner].astype(np.int64) + 4 * (st[:, 1] * (size[:, 0] + 1) + st[:, 0])
        lit = (f["lightofs"][owner] >= 0) & (ofs + 4 <= len(self.lighting))
        light = np.full((total, 3), 0.6, np.float32)
        raw = self.lighting[ofs[lit][:, None] + np.arange(4)]
        light[lit] = raw[:, :3] * np.exp2(raw[:, 3].astype(np.int8).astype(np.float32))[:, None] / 255.0
        refl = np.array([t[3] for t in self.texdata], np.float32)[ti["texdata"]][owner]
        # fan triangulation; Source winds faces clockwise, so flip for counter-clockwise fronts
        nt = ne - 2
        tri_owner = np.repeat(np.arange(len(idx)), nt)
        k = np.arange(int(nt.sum())) - np.repeat(np.concatenate([[0], np.cumsum(nt)[:-1]]), nt)
        first = start[tri_owner]
        tris = np.stack([first, first + k + 2, first + k + 1], 1)
        return (p + offset[idx][owner]).astype("f4"), light, refl, tris.reshape(-1).astype("u4")

    # ------------------------------------------------------------------ leaves
    def _tree(self):
        if not hasattr(self, "_nodes"):
            pl = np.frombuffer(self.lump(PLANES), np.dtype([("n", "<f4", 3), ("d", "<f4"), ("t", "<i4")]))
            nd = np.frombuffer(self.lump(NODES), np.dtype([("plane", "<i4"), ("ch", "<i4", 2), ("x", "V20")]))
            raw = self.lump(LEAFS)
            size = 56 if self.version <= 19 else 32
            head = np.dtype({"names": ["contents", "cluster", "area"], "formats": ["<i4", "<i2", "<u2"],
                             "offsets": [0, 4, 6], "itemsize": size})
            self._nodes = (pl["n"][nd["plane"]].astype(np.float64), pl["d"][nd["plane"]].astype(np.float64), nd["ch"])
            self._leafs = np.frombuffer(raw, head, count=len(raw) // size)
        return self._nodes, self._leafs

    def leaf_of(self, points):
        """Leaf record under each point (vectorised tree walk)."""
        (n, d, ch), leafs = self._tree()
        points = np.atleast_2d(points).astype(np.float64)
        node = np.zeros(len(points), np.int64)
        while (node >= 0).any():
            a = np.flatnonzero(node >= 0)
            side = ((n[node[a]] * points[a]).sum(1) - d[node[a]] < 0).astype(int)
            node[a] = ch[node[a], side]
        return leafs[-node - 1]

    def _solids(self):
        """Every brush a GoldSrc compiler would make solid: (lows, highs, first plane, planes (n,3), distances).
        Triggers are marked solid in the file as well, and one of them can span a whole stage, so they are left out."""
        if not hasattr(self, "_solid_cache"):
            brush = self._array(18, np.dtype("<i4")).reshape(-1, 3)
            side = self._array(19, np.dtype([("plane", "<u2"), ("texinfo", "<i2"), ("disp", "<i2"), ("bevel", "<i2")]))
            plane = self._array(1, np.dtype([("n", "<f4", 3), ("d", "<f4"), ("type", "<i4")]))
            brush = brush[((brush[:, 2] & 0xB) != 0) & (brush[:, 1] >= 4)]          # solid, window, grate
            named = np.array([t[0].startswith(("tools/toolstrigger", "tools/toolsteleport")) for t in self.texdata] + [False])
            trigger = np.append(named[self.texinfo["texdata"]] | (self.texinfo["flags"] & SURF_TRIGGER != 0), False)
            lo, hi, first, normal, dist = [], [], [0], [], []
            for start, count, _ in brush:
                if trigger[side["texinfo"][start:start + count]].any():
                    continue
                p = plane[side["plane"][start:start + count]]
                n, d = p["n"].astype(np.float64), p["d"].astype(np.float64)
                a, b = np.full(3, -np.inf), np.full(3, np.inf)                      # vbsp gives every brush its box sides
                for k in range(3):
                    if (up := n[:, k] > 0.99999).any(): b[k] = d[up].min()
                    if (down := n[:, k] < -0.99999).any(): a[k] = -d[down].min()
                lo.append(a); hi.append(b); normal.append(n); dist.append(d); first.append(first[-1] + count)
            self._solid_cache = (np.array(lo).reshape(-1, 3), np.array(hi).reshape(-1, 3), np.array(first),
                                 np.concatenate(normal or [np.zeros((0, 3))]), np.concatenate(dist or [np.zeros(0)]))
        return self._solid_cache

    def in_brush(self, points):
        """True for points inside a brush. The leaves alone don't tell: Source leaves func_detail brushes out of them."""
        points = np.atleast_2d(points).astype(np.float64)
        lo, hi, first, normal, dist = self._solids()
        out = np.zeros(len(points), bool)
        for at in range(0, len(points), 1024):
            p = points[at:at + 1024]
            near = np.flatnonzero((lo <= p.max(0)).all(1) & (hi >= p.min(0)).all(1))
            a, b = np.nonzero(((lo[near] <= p[:, None]) & (hi[near] >= p[:, None])).all(2))     # point a is in the box of brush b
            b = near[b]
            sides = first[b + 1] - first[b]
            pair = np.repeat(np.arange(len(a)), sides)
            k = np.arange(len(pair)) - np.repeat(np.cumsum(sides) - sides - first[b], sides)
            beyond = (normal[k] * p[a[pair]]).sum(1) > dist[k]
            out[at + a[np.bincount(pair, beyond, len(a)) == 0]] = True
        return out

    def skybox_flags(self, disps):
        """True for displacements in the 3D skybox (the area of the map that holds sky_camera)."""
        cam = [vec(e.get("origin")) for e in self.entities if e.get("classname") == "sky_camera"]
        out = np.zeros(len(disps), bool)
        if not cam or not disps:
            return out
        sky = int(self.leaf_of(cam[0])["area"][0]) & 0x1FF
        if not sky:
            return out
        for i, d in enumerate(disps):
            pts = d["pos"][::max(1, d["n"] // 2), ::max(1, d["n"] // 2)].reshape(-1, 3)
            leaf = self.leaf_of(np.concatenate([pts + d["normal"] * 4, pts + (0, 0, 4)]))
            area = (leaf["area"] & 0x1FF)[(leaf["contents"] & 1) == 0]
            area = area[area > 0]
            out[i] = len(area) > 0 and np.bincount(area).argmax() == sky
        return out
