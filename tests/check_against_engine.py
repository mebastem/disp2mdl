"""Compare baked colours with pictures the Source engine itself took: the cube maps stored in compiled maps.
Rays go from each cube map's position to the terrain; the cube map pixel is what the engine drew there.
usage: check_against_engine.py map.bsp"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))
import numpy as np
from disp2mdl import bake, session, vtf

s = session.Scene(sys.argv[1])
pak = s.map.pakfile()
cubes = [(n, [int(v) for v in m.groups()]) for n in pak.namelist()
         if (m := re.search(r"/c(-?\d+)_(-?\d+)_(-?\d+)\.vtf$", n.lower()))]
tri, tile_of, grid = [], [], []
for i, t in enumerate(s.tiles):
    q = session._triangles(t); n = t["n"]
    tri.append(t["pos"].reshape(-1, 3)[q]); tile_of += [i] * len(q)
    grid.append(np.stack([q % (n + 1), q // (n + 1)], -1) / n)
nd = len(tile_of)
wp, _, _, wi = s.map.brush_mesh()
T = np.concatenate(tri + [wp[wi.reshape(-1, 3)].astype(float)]); G = np.concatenate(grid)
e1, e2 = T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]


def lookup(faces, d):
    x, y, z = d; a = np.abs(d); k = int(a.argmax())
    f, sc, tc = [(0, -z, -y) if x > 0 else (1, z, -y), (2, x, z) if y > 0 else (3, x, -z), (4, x, -y) if z > 0 else (5, -x, -y)][k]
    im = faces[f]; h = im.shape[0]
    u, v = ((sc / a[k] + 1) / 2 * h, (tc / a[k] + 1) / 2 * h)
    r = im[int(np.clip(v - 1, 0, h - 1)):int(np.clip(v + 2, 1, h)), int(np.clip(u - 1, 0, h - 1)):int(np.clip(u + 2, 1, h)), :3].astype(float)
    return r.reshape(-1, 3).mean(0), r.reshape(-1, 3).std(0).mean()


rng, rows = np.random.default_rng(0), []
for name, at in cubes[:: max(1, len(cubes) // 14)]:
    data = pak.read(name)
    try:
        faces = [vtf.decode(data, 1024, f)[0] for f in range(6)]
    except vtf.VtfError:
        continue
    o = np.array(at, float)
    for d in rng.normal(size=(90, 3)) * (1, 1, .8) - (0, 0, .5):
        d /= np.linalg.norm(d)
        p = np.cross(d, e2); det = (e1 * p).sum(1); ok = np.abs(det) > 1e-9; inv = np.where(ok, 1 / np.where(ok, det, 1), 0)
        w = o - T[:, 0]; u = (w * p).sum(1) * inv; q = np.cross(w, e1); v = (q @ d) * inv; t = (e2 * q).sum(1) * inv
        t = np.where(ok & (u >= 0) & (v >= 0) & (u + v <= 1) & (t > 4), t, np.inf); k = int(t.argmin())
        if not np.isfinite(t[k]) or k >= nd or t[k] > 900:
            continue
        XY = G[k][0] * (1 - u[k] - v[k]) + G[k][1] * u[k] + G[k][2] * v[k]
        tile = s.tiles[tile_of[k]]; m = s.material(tile["material"], tile["reflectivity"])
        if tile["lightmap"] is None or m.unlit or m.mode == "masked":
            continue
        got, noise = lookup(faces, d)
        if noise > 14:                      # an edge in the picture: another object is in the way
            continue
        # average over the footprint of the cube map pixels
        r = t[k] * 3 / faces[0].shape[0] / max(tile["len_x"], tile["len_y"])
        X, Y = np.clip(np.meshgrid(XY[0] + np.linspace(-r, r, 7), XY[1] + np.linspace(-r, r, 7)), 0, 1).astype(np.float32)
        nolight = np.moveaxis(bake.shade({**tile, "lightmap": None}, m, X, Y, (256, 256))[0], 0, -1)
        lm = tile["lightmap"].astype(np.float32); h, w_ = lm.shape[:2]
        light = np.moveaxis(bake.bilinear(np.moveaxis(lm, 2, 0), X * (w_ - 1) + .5, Y * (h - 1) + .5, wrap=False), 0, -1)
        rows.append([got.mean() / 255, nolight.mean(), light.mean(), t[k]])
R = np.array(rows).reshape(-1, 4)
if len(R) < 10:
    sys.exit(f"{s.map.name}: only {len(R)} usable rays from {len(cubes)} cube maps")
real, albedo, light = R[:, 0], R[:, 1], R[:, 2]
old = np.clip(albedo * 2 * np.clip(light / 2, 0, 1) ** (1 / 2.2), 0, 1)
new = np.clip(albedo * np.clip(light ** (1 / 2.2), 0, 2), 0, 1)
fit = (real > .03) & (real < .92)
if fit.sum() < 10:
    sys.exit(f"{s.map.name}: its cube maps are blank (never built), nothing to compare")
print(f"{s.map.name}: {len(R)} rays, {len(cubes)} cube maps. engine/bake brightness, median [quartiles]:")
for n, p in (("old 2*(L/2)^(1/2.2)", old), ("new L^(1/2.2)", new)):
    q = np.percentile(real[fit] / p[fit], [50, 25, 75]); print(f"   {n:20s} {q[0]:.2f} [{q[1]:.2f} {q[2]:.2f}]   mean error {np.abs(real - p).mean() * 255:.1f} of 255   correlation {np.corrcoef(real, p)[0, 1]:.2f}")
