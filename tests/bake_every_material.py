"""Bake one displacement of every material in every installed map, to catch materials that break the baker."""
import sys, time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1]))
from disp2mdl import bsp, content, session

def run(path):
    try:
        if not bsp.count_displacements(path): return None
        s, seen, bad = session.Scene(path), set(), []
        for i, t in enumerate(s.tiles):
            if t["material"] in seen: continue
            seen.add(t["material"])
            try:
                d = s.skin(i, 64, 32, 8, 1.0); assert len(d) == 4 + 768 + 64 * 32
            except Exception as e: bad.append(f"{t['material']}: {type(e).__name__} {e}")
        return path.stem, len(s.tiles), len(seen), bad
    except bsp.BspError as e: return path.stem, 0, 0, [str(e)]

if __name__ == "__main__":
    roots = [Path(p) for p in sys.argv[1:]] or [g.folder for g in content.installed_games()]
    t = time.time()
    with ProcessPoolExecutor(6) as ex: rows = [r for r in ex.map(run, sorted({p for r in roots for p in r.rglob("*.bsp")})) if r]
    print(f"{len(rows)} maps, {sum(r[1] for r in rows)} displacements, {sum(r[2] for r in rows)} materials baked, {sum(len(r[3]) for r in rows)} problems, {time.time() - t:.0f}s")
    for r in rows:
        for b in r[3]: print("  ", r[0], b)
