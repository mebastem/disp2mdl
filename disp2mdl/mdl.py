"""Writes GoldSrc studio models (version 10) byte by byte, without studiomdl: exact positions, exact bounds, no rotation.

Limits are the engine's own. Geometry is sent as triangle fans, eight triangles around every other grid vertex.
"""
import struct
from functools import lru_cache

import numpy as np

MAX_VERTS, MAX_SKINS, MAX_PARTS, MAX_TRIS = 2048, 100, 32, 20000
FULLBRIGHT, MASKED = 4, 64


class ModelError(Exception):
    pass


# ------------------------------------------------------------------ one displacement as triangle fans
def _fans(n, extra):
    """Fans as lists of grid vertices (y, x) or (a, b, i): extra point i on side a-b. Clockwise from the front, as the
    engine wants. Every triangle of Source's pattern has exactly one corner with odd x and even y: those are the centres."""
    out = []

    def between(a, b):
        return [(a, b, i) for i in range(len(extra.get((a, b), ())))]

    def corner(a, b, c):                    # one triangle with extra points on sides a-b and b-c
        ab, bc = between(a, b), between(b, c)
        if ab and bc:
            out.append([c, a, *ab])
            out.append([ab[-1], b, *bc, c])
        else:
            out.append([c, a, *ab, b] if ab else [a, b, *bc, c])

    ring = [(0, 1), (1, 1), (1, 0), (1, -1), (0, -1), (-1, -1), (-1, 0), (-1, 1), (0, 1)]
    for y in range(0, n + 1, 2):
        for x in range(1, n, 2):
            c = (y, x)
            around = [(y + dy, x + dx) for dy, dx in (ring[4:] if y == n else ring[:5] if y == 0 else ring)]
            if y in (0, n):
                if (c, around[0]) in extra:
                    corner(c, around[0], around[1])
                    around = around[1:]
                if (around[-1], c) in extra:
                    corner(around[-2], around[-1], c)
                    around = around[:-1]
            fan = [c, around[0]]
            for a, b in zip(around, around[1:]):
                fan += between(a, b) + [b]
            if len(fan) > 2:
                out.append(fan)
    return [f[:1] + f[:0:-1] for f in out]              # the grid runs counter-clockwise from the front


def _commands(fans, number):
    """-> (int16 template, positions of the vertex slots in it, vertex number per slot, triangles)"""
    out, slots, ids, tris = [], [], [], 0
    for f in fans:
        out.append(-len(f))
        for v in f:
            slots.append(len(out))
            ids.append(number(v))
            out += (0, 0, 0, 0)
        tris += len(f) - 2
    out.append(0)
    return np.array(out, "<i2"), np.array(slots), np.array(ids), tris


@lru_cache(None)
def _plain(n):
    return _commands(_fans(n, {}), lambda v: v[0] * (n + 1) + v[1])


def surface(pos, extra, width, height, border=8):
    """One sealed displacement -> (points, commands, vertex slots, point per slot, triangles); texture pixels filled in."""
    n = pos.shape[0] - 1
    y, x = np.mgrid[:n + 1, :n + 1]
    points, at = [pos.reshape(-1, 3)], [np.stack([x, y], -1).reshape(-1, 2).astype(float)]
    if extra:
        first, total = {}, (n + 1) ** 2
        for (a, b), p in extra.items():
            if (b, a) in first:
                continue
            first[a, b] = total
            total += len(p)
            pa, d = pos[a], pos[b] - pos[a]
            t = np.clip((p - pa) @ d / (d @ d), 0, 1)[:, None]
            points.append(p)
            at.append(np.array(a[::-1], float) + (np.array(b[::-1], float) - a[::-1]) * t)

        def number(v):
            if len(v) == 2:
                return v[0] * (n + 1) + v[1]
            a, b, i = v
            return first[a, b] + i if (a, b) in first else first[b, a] + len(extra[a, b]) - 1 - i
        cmds, slots, ids, tris = _commands(_fans(n, extra), number)
    else:
        cmds, slots, ids, tris = _plain(n)
        cmds = cmds.copy()
    size = np.array([width, height])
    pad = np.minimum(border, size // 8)
    st = np.floor(pad + np.concatenate(at) / n * (size - 2 * pad) + 0.5).astype(int)
    cmds[slots + 2], cmds[slots + 3] = st[ids, 0], st[ids, 1]
    return np.concatenate(points), cmds, slots, ids, tris


# ------------------------------------------------------------------ the file
def _name(s, size):
    raw = s.encode("ascii", "replace")
    if len(raw) >= size:
        raise ModelError(f"The name {s} is too long.")
    return raw.ljust(size, b"\0")


def build(name, parts, skins):
    """name: file name with .mdl.  parts: [[(surface(...), normal, skin number), ...], ...], each part one body part.
    skins: [(texture name, masked, width, height, indices, palette), ...]  ->  the file's bytes"""
    if len(skins) > MAX_SKINS or len(parts) > MAX_PARTS:
        raise ModelError(f"{name} would need {len(skins)} skins and {len(parts)} parts. GoldSrc allows {MAX_SKINS} and {MAX_PARTS}.")
    out = bytearray(244)

    def add(raw):
        out.extend(b"\0" * (-len(out) % 4))
        at = len(out)
        out.extend(raw)
        return at

    everything = np.concatenate([s[0] for part in parts for s, _, _ in part])
    lo, hi = np.floor(everything.min(0)) - 1, np.ceil(everything.max(0)) + 1
    bone = add(struct.pack("<32s8i12f", b"root", -1, 0, *[-1] * 6, *[0.0] * 6, *[1.0] * 6))
    hitbox = add(struct.pack("<2i6f", 0, 0, *lo, *hi))
    group = add(struct.pack("<32s64s2i", b"default", b"", 0, 0))
    anim = add(struct.pack("<6H", *[0] * 6))
    sequence = add(struct.pack("<32sf10i3f2i6f2i6f6i", b"idle", 1.0, *[0] * 5, 1, *[0] * 4, 0.0, 0.0, 0.0, 0, 0, *lo, *hi,
                               1, anim, *[0.0] * 6, *[0] * 6))
    bodies = add(bytes(76 * len(parts)))
    triangles = 0
    for b, part in enumerate(parts):
        label = _name(f"part{b + 1:02d}", 64)
        model = add(bytes(112))
        struct.pack_into("<64s3i", out, bodies + 76 * b, label, 1, 1, model)
        offset = np.cumsum([0] + [len(s[0]) for s, _, _ in part])
        points, same = np.unique(np.concatenate([s[0] for s, _, _ in part]), axis=0, return_inverse=True)
        same = same.reshape(-1)
        if len(points) > MAX_VERTS:
            raise ModelError(f"{name} has {len(points)} vertices in one part. GoldSrc allows {MAX_VERTS}.")
        info, norm_info = add(bytes(len(points))), add(bytes(len(part)))
        verts = add(points.astype("<f4").tobytes())
        normals = add(np.array([n for _, n, _ in part], "<f4").tobytes())
        meshes = add(bytes(20 * len(part)))
        for m, ((_, cmds, slots, ids, tris), _, skin) in enumerate(part):
            cmds = cmds.copy()
            cmds[slots], cmds[slots + 1] = same[ids + offset[m]], m       # one normal per mesh, in mesh order
            struct.pack_into("<5i", out, meshes + 20 * m, tris, add(cmds.tobytes()), skin, 1, 0)
            triangles += tris
        struct.pack_into("<64sif10i", out, model, label, 0, 0.0, len(part), meshes, len(points), info, verts,
                         len(part), norm_info, normals, 0, 0)
    textures = add(bytes(80 * len(skins)))
    refs = add(np.arange(len(skins), dtype="<i2").tobytes())
    add(b"")
    pixels = len(out)                       # the engine drops everything from here on once the skins are on the GPU
    for i, (label, masked, w, h, idx, pal) in enumerate(skins):
        struct.pack_into("<64s4i", out, textures + 80 * i, _name(label, 64), FULLBRIGHT | (MASKED if masked else 0), w, h,
                         add(idx + pal))
    add(b"")
    struct.pack_into("<4si64si15fi", out, 0, b"IDST", 10, _name(name, 64), len(out), 0, 0, 0, *lo, *hi, *lo, *hi, 0)
    struct.pack_into("<26i", out, 140, 1, bone, 0, hitbox, 1, hitbox, 1, sequence, 1, group, len(skins), textures, pixels,
                     len(skins), 1, refs, len(parts), bodies, 0, bodies, 0, 0, 0, 0, 0, bodies)
    return bytes(out), triangles
