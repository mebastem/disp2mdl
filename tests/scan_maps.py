"""Open every Source map found on this PC and report what its displacements need. usage: scan_maps.py [folder ...]"""
import sys
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))
from disp2mdl import bsp, content, material


def scan(path):
    t = time.time()
    try:
        if not bsp.count_displacements(path):
            return path, 0, None
        m = bsp.SourceMap(path)
        d = m.displacements()
        mats = material.Materials(content.Content(m), m.name)
        used = {x["material"]: x["reflectivity"] for x in d}
        loaded = {n: mats.load(n, r) for n, r in used.items()}
        feats = Counter()
        for x in loaded.values():
            feats[x.shader] += 1
            for k in ("base2", "modulate", "detail"):
                feats[k] += getattr(x, k) is not None
            feats["seamless"] += x.seamless > 0
            feats["masked"] += x.mode == "masked"
            feats["transform"] += not (x.transform == [[1, 0, 0], [0, 1, 0]]).all()
            feats["tint"] += x.tint != (1.0, 1.0, 1.0)
        bad = [(x.name, x.status, x.note) for x in loaded.values() if x.status != "ok"]
        info = dict(v=m.version, hdr=m.hdr_only, sky=int(m.skybox_flags(d).sum()), nolm=sum(x["lightmap"] is None for x in d),
                    styles=sum(x["styles"] > 1 for x in d), brush=len(m.brush_mesh()[3]) // 3, t=round(time.time() - t, 1))
        return path, len(d), (info, feats, bad)
    except Exception as e:
        return path, -1, f"{type(e).__name__}: {e}"


if __name__ == "__main__":
    roots = [Path(p) for p in sys.argv[1:]] or [g.folder for g in content.installed_games()]
    maps = sorted({p for r in roots for p in r.rglob("*.bsp")})
    total, empty, notes = Counter(), 0, []
    with ProcessPoolExecutor(6) as ex:
        for path, n, r in ex.map(scan, maps):
            if n == 0:
                empty += 1
            elif n < 0:
                print("FAIL", path.name, r)
            else:
                info, feats, bad = r
                total += feats
                print(f"{path.name:34s} {n:5d} disps  {info}")
                notes += [(path.name, *b) for b in bad]
    print(f"{len(maps)} maps, {empty} without displacements\nfeatures: {dict(total)}")
    for x in notes:
        print("  ", *x)
