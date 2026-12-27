"""Build every model of the given maps with blank skins and read them back: shape, front sides, texture coordinates,
bounds, engine limits, and how many cracks were left between displacements.   check_models.py map.bsp ..."""
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path[:0] = [str(Path(__file__).parents[1]), str(Path(__file__).parent)]
import numpy as np
from scipy.spatial import cKDTree
from disp2mdl import bake, bsp, export, mdl, plan, seal
import readmdl


def cracks(shapes, normals):
    """Rim points that nearly touch another displacement's rim without being on it: (count, worst gap). Sheets lying over
    each other don't count: there the gap points out of both surfaces, and both continue to the same side."""
    sides, points, owner, step, inner = [], [], [], [], []
    for i, (g, extra) in enumerate(shapes):
        r = [tuple(v) for v in seal.border(len(g) - 1).tolist()]
        line = []
        for a, b in zip(r, r[1:] + r[:1]):
            line += [g[a], *extra.get((a, b), ())]
        line = np.array(line)
        nxt = np.roll(line, -1, 0)
        sides.append(np.stack([line, nxt], 1)); points.append(line); owner += [i] * len(line)
        mid = g[1:-1, 1:-1].reshape(-1, 3); inner.append(mid[((line[:, None] - mid) ** 2).sum(2).argmin(1)] - line)
        l = np.linalg.norm(nxt - line, axis=1); step.append(np.minimum(l, np.roll(l, 1)))
    S, P, owner, step = np.concatenate(sides), np.concatenate(points), np.array(owner), np.concatenate(step)
    hits = cKDTree(P).query_ball_point(S.mean(1), np.linalg.norm(S[:, 1] - S[:, 0], axis=1) / 2 + 8)
    s = np.repeat(np.arange(len(S)), [len(h) for h in hits]); p = np.concatenate([np.asarray(h, int) for h in hits])
    keep = owner[s] != owner[p]; s, p = s[keep], p[keep]
    d = S[s, 1] - S[s, 0]; t = np.clip(((P[p] - S[s, 0]) * d).sum(1) / np.maximum((d * d).sum(1), 1e-9), 0, 1)
    off = np.linalg.norm(P[p] - S[s, 0] - d * t[:, None], axis=1)
    I = np.concatenate(inner); I /= np.maximum(np.linalg.norm(I, axis=1, keepdims=True), 1e-9); F = np.array(normals)[owner]
    gap = P[p] - S[s, 0] - d * t[:, None]; sheet = ((I[s] * I[p]).sum(1) > .9) & (np.abs((gap * F[p]).sum(1)) > .7 * off) & (off > .25)
    s, p, off = s[~sheet], p[~sheet], off[~sheet]
    near = np.full(len(P), 99.0); np.minimum.at(near, p, off)
    open_ = (near > 1e-3) & (near < np.minimum(8, .45 * step))
    return int(open_.sum()), float(near[open_].max()) if open_.any() else 0.0


def run(path):
    m = bsp.SourceMap(path); tiles = m.displacements()
    if not tiles: return f"{m.name}: no displacements"
    lo = np.array([t["pos"].reshape(-1, 3).min(0) for t in tiles]); hi = np.array([t["pos"].reshape(-1, 3).max(0) for t in tiles])
    groups = plan.group(lo, hi); sizes = [bake.skin_size(t, 4.0, 512) for t in tiles]
    t0 = time.time(); shapes = seal.seal(tiles); t1 = time.time()
    blank = lambda i: bytes(4 + 768 + sizes[i][0] * sizes[i][1])
    spot = export.Origins(m); total = tris = bad_front = 0; odd = 0; worst_uv = worst_move = 0.0; lost = []
    for k in range(groups.max() + 1):
        ids = np.flatnonzero(groups == k).tolist()
        o, inside = spot.find([shapes[i][0] for i in ids], [tiles[i]["normal"] for i in ids])
        if not inside: lost.append(k)
        raw, n = export.model(f"disp{k:02d}.mdl", ids, tiles, shapes, sizes, blank, o)
        r = readmdl.read(raw); total += len(raw); tris += n
        V = np.concatenate([p.verts for p in r.parts])
        assert len(r.textures) == len(ids) <= 100 and len(r.parts) <= 32 and all(len(p.verts) <= 2048 for p in r.parts), "engine limits"
        assert (V >= r.seq_box[0]).all() and (V <= r.seq_box[1]).all() and (r.box == np.tile(r.seq_box, (2, 1))).all(), "bounds"
        meshes = {x.tex.name: x for p in r.parts for x in p.meshes}; at = {id(x): p.verts for p in r.parts for x in p.meshes}
        for j, i in enumerate(ids):
            x = meshes[f"t{j:02d}.bmp"]; t = tiles[i]; n = t["n"]; P = at[id(x)][x.tris[..., 0]].astype(float) + o
            # texture coordinate -> place on the displacement -> must be where the vertex is
            W, H = sizes[i]; pad = np.minimum(8, np.array([W, H]) // 8)
            uv = np.clip((x.tris[..., 2:] - pad) / (np.array([W, H]) - 2 * pad), 0, 1)
            idx, w = bake.triangle_weights(uv[..., 0], uv[..., 1], n); q = np.moveaxis(bake.interpolate(shapes[i][0], idx, w), 0, -1)
            # measured in pixels against the stretch right there, on corners that are grid points
            gx, gy = np.rint(uv[..., 0] * n).astype(int), np.rint(uv[..., 1] * n).astype(int); hit = np.linalg.norm(shapes[i][0][gy, gx] - P, axis=-1) < 1e-3
            px = np.hypot((uv[..., 0] - gx / n) * (W - 2 * pad[0]), (uv[..., 1] - gy / n) * (H - 2 * pad[1]))[hit]; worst_uv = max(worst_uv, px.max())
            far = np.linalg.norm(q - P, axis=-1); odd += int((~hit & (far > 2 * max(t["len_x"] / W, t["len_y"] / H) + 1)).sum())
            # area seen along the flat base must add up to the whole quad, all of it facing the front
            c = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0]) / 2
            g, more = shapes[i]; e = [tuple(v) for v in seal.border(n).tolist()]
            ring = np.array([v for a, b in zip(e, e[1:] + e[:1]) for v in (g[a], *more.get((a, b), ()))])
            want = np.cross(ring, np.roll(ring, -1, 0)).sum(0) / 2
            if np.linalg.norm(c.sum(0) + want) > 1e-3 * np.linalg.norm(c, axis=1).sum() + 1 or want @ t["normal"] < 0: bad_front += 1      # clockwise from the front, like studiomdl
            worst_move = max(worst_move, np.linalg.norm(shapes[i][0] - t["pos"], axis=-1).max())
    normals = [t["normal"] for t in tiles]
    before, after = cracks([(t["pos"], {}) for t in tiles], normals), cracks(shapes, normals)
    extra = sum(len(p) for _, e in shapes for p in e.values()) // 2
    return (f"{m.name}: {len(tiles)} displacements, {groups.max() + 1} models, {tris:,} triangles, {total / 1e6:.1f} MB | sealed in {t1 - t0:.1f}s, "
            f"cracks {before[0]} (worst {before[1]:.2f}) -> {after[0]} (worst {after[1]:.2f}), {extra} points added, largest move {worst_move:.1f} | "
            f"texture off by {worst_uv:.2f} px at most ({odd} added points misplaced), wrong sides {bad_front}, origins not inside {lost} | bytes per triangle "
            f"{(total - sum(w * h + 848 for w, h in sizes) - 1200 * (groups.max() + 1)) / tris:.1f}")


if __name__ == "__main__":
    with ProcessPoolExecutor(5) as ex:
        for f in [ex.submit(run, p) for p in sys.argv[1:]]: print(f.result(), flush=True)
