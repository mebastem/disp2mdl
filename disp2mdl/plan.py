"""Decides which displacements share a model, and how big each model file will be."""
import numpy as np

MAX_VERTS = 2000            # per submodel; the engine stops at 2048
FILE_HEADER, SKIN_HEADER = 1200, 80 + 768


def group(lo, hi, max_tiles=64, max_extent=8192.0):
    """Merge the closest pair of groups until limits stop it (neighbours first, then the most compact).
    lo, hi: (n, 3) bounds. Returns a group number per tile, numbered by size order of first tile."""
    n = len(lo)
    lo, hi, count = lo.astype(np.float32).copy(), hi.astype(np.float32).copy(), np.ones(n, int)
    owner, alive = np.arange(n), np.ones(n, bool)
    if n < 2:
        return np.zeros(n, int)

    def scores(i):
        gap = np.maximum(np.maximum(lo[i] - hi, lo - hi[i]).max(1), 0)
        ext = (np.maximum(hi[i], hi) - np.minimum(lo[i], lo)).max(1)
        s = np.where((count + count[i] <= max_tiles) & (ext <= max_extent) & alive, gap + ext * 1e-3, np.inf)
        s[i] = np.inf
        return s

    table = np.stack([scores(i) for i in range(n)])
    best = table.argmin(1)
    value = table[np.arange(n), best]
    while True:
        i = int(value.argmin())
        if not np.isfinite(value[i]):
            break
        j = int(best[i])
        i, j = min(i, j), max(i, j)
        lo[i], hi[i] = np.minimum(lo[i], lo[j]), np.maximum(hi[i], hi[j])
        count[i] += count[j]
        alive[j] = False
        owner[owner == j] = i
        table[j], table[:, j], value[j] = np.inf, np.inf, np.inf
        s = scores(i)
        table[i], table[:, i] = s, s
        stale = np.flatnonzero(alive & ((best == i) | (best == j)))
        better = alive & (s < value)
        best[better], value[better] = i, s[better]
        for k in np.append(stale, i):
            best[k] = table[k].argmin()
            value[k] = table[k, best[k]]
    _, first, number = np.unique(owner, return_index=True, return_inverse=True)
    return np.argsort(np.argsort(first))[number]
