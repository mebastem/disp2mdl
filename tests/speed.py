"""Bake speed: one thread, then a pool, on a map. usage: speed.py map.bsp [threads]"""
import sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1]))
from disp2mdl import bake, bsp, content, material
m = bsp.SourceMap(sys.argv[1]); d = m.displacements(); bake.smooth_normals(d)
mats = material.Materials(content.Content(m), m.name); load = {x["material"]: mats.load(x["material"]) for x in d}
job = lambda x: bake.bake(x, load[x["material"]], *bake.skin_size(x, 4.0, 512))[0].size
some = d[::max(1, len(d) // 48)][:48]; job(some[0])
t = time.time(); px = sum(map(job, some)); a = time.time() - t
n = int(sys.argv[2]) if len(sys.argv) > 2 else 8
with ThreadPoolExecutor(n) as ex:
    t = time.time(); sum(ex.map(job, some)); b = time.time() - t
print(f"{m.name}: {len(some)} skins, {px/1e6:.1f}M pixels, {a/len(some)*1000:.0f} ms each alone, {b/len(some)*1000:.0f} ms each with {n} threads")
