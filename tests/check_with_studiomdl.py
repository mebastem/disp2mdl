"""Second opinion on the model writer: the same displacements go through Valve's studiomdl as SMD files, the way the old
exporter did it, and both models must agree on every triangle, front side, texture coordinate and pixel.
check_with_studiomdl.py map.bsp [models]"""
import os
import subprocess
import sys
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path[:0] = [str(Path(__file__).parents[1]), str(Path(__file__).parent)]
import numpy as np
from PIL import Image
from disp2mdl import bake, bsp, export, plan, seal
import readmdl

STUDIOMDL = Path(os.environ.get("STUDIOMDL") or Path(__file__).parents[2] / "gchimp-Windows/gchimp/dist/studiomdl.exe")


def corners(m, turn):
    out = Counter()
    for p in m.parts:
        for x in p.meshes:
            v = p.verts[x.tris[..., 0]].astype(float)
            if turn: v = np.stack([-v[..., 1], v[..., 0], v[..., 2]], -1)       # its idle sequence turns models by 90 degrees
            for a, st in zip(np.round(v * 32).astype(int).tolist(), x.tris[..., 2:].tolist()):
                c = [(*q, *t) for q, t in zip(a, st)]; k = c.index(min(c)); out[(x.tex.name.lower(), *c[k:], *c[:k])] += 1
    return out


def smd(tiles, sizes, ids, shapes, origin, names):
    out = ["version 1", "nodes", '0 "root" -1', "end", "skeleton", "time 0", "0 0 0 0 0 0 0", "end", "triangles"]
    for i in ids:
        g, n, (w, h), nr = shapes[i][0] - origin, tiles[i]["n"], sizes[i], tiles[i]["normal"]
        px, py = min(8, w // 8) / w, min(8, h // 8) / h
        for y in range(n):
            for x in range(n):
                a, b, c, d = (y, x), (y, x + 1), (y + 1, x), (y + 1, x + 1)
                for t in ([(a, b, c), (b, d, c)] if (x + y) % 2 == 0 else [(a, b, d), (a, d, c)]):
                    out.append(names[i])
                    for q in t:         # counter-clockwise from the front, turned back by 90 degrees, v counted from the bottom
                        p = g[q]; out.append(f"0 {p[1]:.5f} {-p[0]:.5f} {p[2]:.5f} {nr[1]:.4f} {-nr[0]:.4f} {nr[2]:.4f} "
                                             f"{px + q[1] / n * (1 - 2 * px):.6f} {1 - py - q[0] / n * (1 - 2 * py):.6f}")
    return "\n".join(out + ["end"]) + "\n"


def check(k, tiles, sizes, ids, shapes, origin):
    rng = np.random.default_rng(k); skins = {i: bytes(4) + rng.integers(0, 256, 768 + sizes[i][0] * sizes[i][1], np.uint8).tobytes() for i in ids}
    ours = readmdl.read(export.model("a.mdl", ids, tiles, shapes, sizes, skins.get, origin)[0])
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp); names = {i: f"t{j:02d}.bmp" for j, i in enumerate(ids)}; parts, room = [[]], 0
        for i in ids:
            im = Image.frombytes("P", sizes[i], skins[i][772:]); im.putpalette(skins[i][4:772]); im.save(tmp / names[i])
            if room + shapes[i][0].size // 3 > 1900: parts.append([]); room = 0
            parts[-1].append(i); room += shapes[i][0].size // 3
        for b, p in enumerate(parts): (tmp / f"p{b}.smd").write_text(smd(tiles, sizes, p, shapes, origin, names))
        (tmp / "a.qc").write_text('$modelname "a.mdl"\n$cd "."\n$cdtexture "."\n$scale 1.0\n' + "".join(f'$texrendermode "{n}" fullbright\n' for n in names.values())
                                  + "".join(f'$bodygroup "p{b}"\n{{\nstudio "p{b}"\n}}\n' for b in range(len(parts))) + '$sequence "idle" "p0" fps 1\n')
        r = subprocess.run([str(STUDIOMDL), "a.qc"], cwd=tmp, capture_output=True, text=True)
        if not (tmp / "a.mdl").exists(): return f"model {k}: studiomdl failed\n{r.stdout[-500:]}"
        ref = readmdl.read((tmp / "a.mdl").read_bytes())
    a, b = corners(ours, False), corners(ref, True); T = lambda m: {t.name.lower(): t for t in m.textures}
    x, y = T(ours), T(ref); wrong = sum(x[n].idx != y[n].idx or x[n].pal != y[n].pal or x[n].flags != y[n].flags for n in x)
    words = lambda m: sum(q.words for p in m.parts for q in p.meshes)
    # where they differ, how far apart are the texture coordinates of the same corner?
    pixel = lambda c: {(q[0], v[:3]): v[3:] for q in c for v in q[1:]}
    d, e = pixel(a - b), pixel(b - a); far = max((max(abs(u - v) for u, v in zip(d[k_], e.get(k_, (999, 999)))) for k_ in d), default=0)
    return f"model {k}: {sum(a.values())} triangles, studiomdl {sum(b.values())}, different {(a - b).total()} (by {far} px at most), skins or flags different {wrong} of {len(x)}, draw commands {words(ours):,} vs {words(ref):,} words"


if __name__ == "__main__":
    m = bsp.SourceMap(sys.argv[1]); tiles = m.displacements(); sizes = [bake.skin_size(t, 8.0, 256) for t in tiles]
    group = plan.group(np.array([t["pos"].reshape(-1, 3).min(0) for t in tiles]), np.array([t["pos"].reshape(-1, 3).max(0) for t in tiles]))
    shapes = [(seal.snap(t["pos"]), {}) for t in tiles]; spot = export.Origins(m); jobs = []
    with ThreadPoolExecutor(6) as ex:
        for k in range(min(group.max() + 1, int(sys.argv[2]) if len(sys.argv) > 2 else 6)):
            ids = np.flatnonzero(group == k).tolist(); jobs.append(ex.submit(check, k, tiles, sizes, ids, shapes, spot.find([shapes[i][0] for i in ids], [tiles[i]["normal"] for i in ids])[0]))
        print(m.name); [print("  " + j.result()) for j in jobs]
