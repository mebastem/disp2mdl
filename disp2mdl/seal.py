"""Closes the cracks between neighbouring displacements, so no light shows through between models.

Border vertices of different displacements that nearly touch become one point. A border vertex that lies on the side of
a coarser neighbour is added to that neighbour as an extra point. Everything ends up on a 1/32 unit grid, which stays
exact in the engine's floats even when the two sides belong to models with different origins.
"""
from collections import defaultdict
from functools import lru_cache

import numpy as np
from scipy.spatial import cKDTree

GRID, REACH = 32, 8.0
SAME = 0.25             # closer than this is always one point; further apart, sheets lying on each other stay apart


def snap(p):
    return np.round(np.asarray(p, np.float64) * GRID) / GRID


@lru_cache(None)
def border(n):
    """(y, x) of a grid's border vertices, in order around it."""
    return np.array([(0, x) for x in range(n + 1)] + [(y, n) for y in range(1, n + 1)]
                    + [(n, x) for x in range(n - 1, -1, -1)] + [(y, 0) for y in range(n - 1, 0, -1)])


def seal(tiles, reach=REACH):
    """-> per tile (positions [y, x, 3], {(vertex a, vertex b): [points between them, from a to b]}), vertices as (y, x)."""
    grids = [snap(t["pos"]) for t in tiles]
    extra = [{} for _ in tiles]
    if not tiles:
        return []
    rims = [border(g.shape[0] - 1) for g in grids]
    count = np.array([len(r) for r in rims])
    start = np.concatenate([[0], np.cumsum(count)])
    owner = np.repeat(np.arange(len(tiles)), count)
    yx = np.concatenate(rims)
    P = np.concatenate([g[r[:, 0], r[:, 1]] for g, r in zip(grids, rims)])
    after = np.arange(len(P)) + 1
    after[start[1:] - 1] = start[:-1]
    length = np.linalg.norm(P[after] - P, axis=1)
    step = np.minimum(length, length[np.argsort(after)])                        # distance to the nearest rim neighbour
    inner = np.concatenate([g[np.clip(r[:, 0], 1, len(g) - 2), np.clip(r[:, 1], 1, len(g) - 2)] for g, r in zip(grids, rims)]) - P
    inner /= np.maximum(np.linalg.norm(inner, axis=1, keepdims=True), 1e-9)
    front = np.repeat([t["normal"] for t in tiles], count, 0)

    def stacked(a, b, gap, far):
        """Two sheets lying over each other: same direction inwards, and the gap points out of the surface."""
        return (far > SAME) & ((inner[a] * inner[b]).sum(1) > 0.9) & (np.abs((gap * front[a]).sum(1)) > 0.7 * far)

    # 1. vertex to vertex, closest first, never folding two vertices of one displacement together
    pairs = cKDTree(P).query_pairs(reach, output_type="ndarray")
    a, b = pairs[:, 0], pairs[:, 1]
    far = np.linalg.norm(P[a] - P[b], axis=1)
    ok = (owner[a] != owner[b]) & (far <= np.minimum(reach, 0.45 * np.minimum(step[a], step[b]))) & ~stacked(a, b, P[a] - P[b], far) | \
         (owner[a] != owner[b]) & (far <= 1 / GRID)
    parent, members = list(range(len(P))), {}

    def root(k):
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    for i in np.flatnonzero(ok)[np.argsort(far[ok], kind="stable")]:
        ra, rb = root(int(a[i])), root(int(b[i]))
        if ra == rb:
            continue
        ma, mb = members.get(ra) or {owner[ra]}, members.get(rb) or {owner[rb]}
        if not ma & mb:
            parent[rb] = ra
            members[ra] = ma | mb
    knot = np.unique([root(k) for k in range(len(P))], return_inverse=True)[1]   # one knot per welded point
    size = np.bincount(knot)
    K = snap(np.stack([np.bincount(knot, P[:, c]) for c in range(3)], 1) / size[:, None])
    lead = np.zeros(len(K), int)
    lead[knot[::-1]] = np.arange(len(P))[::-1]

    # 2. vertex to side
    A, B = K[knot], K[knot[after]]
    span = np.linalg.norm(B - A, axis=1)
    hits = cKDTree(K).query_ball_point((A + B) / 2, span / 2 + reach)
    seg = np.repeat(np.arange(len(P)), [len(h) for h in hits])
    k = np.concatenate([np.asarray(h, int) for h in hits])
    known = np.unique(knot * len(tiles) + owner)
    free = ~np.isin(k * len(tiles) + owner[seg], known)
    seg, k = seg[free], k[free]
    limit = np.minimum(reach, 0.45 * np.minimum(span[seg], step[lead[k]]))

    def on_side(p, a, b):
        d = b - a
        l2 = np.maximum((d * d).sum(-1), 1e-12)
        t = ((p - a) * d).sum(-1) / l2
        gap = p - a - d * t[..., None]
        return t, gap, np.linalg.norm(gap, axis=-1)

    t, gap, off = on_side(K[k], A[seg], B[seg])
    ok = (t > 0) & (t < 1) & (off <= limit) & ~stacked(seg, lead[k], gap, off)
    fixed, found = set(), defaultdict(list)
    for s, q in zip(seg[ok].tolist(), k[ok].tolist()):
        pa, pb = K[knot[s]], K[knot[after[s]]]
        t = on_side(K[q], pa, pb)[0]
        if not 0 < t < 1:
            continue
        p = K[q] if q in fixed else snap(pa + (pb - pa) * t)
        if np.linalg.norm(p - pa) < 1 / GRID or np.linalg.norm(p - pb) < 1 / GRID:
            continue
        K[q] = p                    # a point moves at most once; later sides take it where it is
        fixed.add(q)
        found[s].append(q)
    for s, qs in found.items():
        pa, d = K[knot[s]], K[knot[after[s]]] - K[knot[s]]
        pts = K[sorted(set(qs), key=lambda q: float((K[q] - pa) @ d))]
        u, v = tuple(yx[s].tolist()), tuple(yx[after[s]].tolist())
        extra[owner[s]][u, v] = pts
        extra[owner[s]][v, u] = pts[::-1]
    for i, (g, r) in enumerate(zip(grids, rims)):
        g[r[:, 0], r[:, 1]] = K[knot[start[i]:start[i + 1]]]
    return list(zip(grids, extra))
