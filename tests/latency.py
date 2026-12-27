"""How long the interactive server calls take on a map. usage: latency.py map.bsp"""
import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1]))
import numpy as np
from disp2mdl import plan, session
t = time.time(); s = session.Scene(sys.argv[1]); a = time.time() - t
lo = np.array([d["pos"].reshape(-1, 3).min(0) for d in s.tiles]); hi = np.array([d["pos"].reshape(-1, 3).max(0) for d in s.tiles])
out = []
for per, reach in ((64, 8192), (8, 8192), (100, 16384)):
    t = time.time(); g = plan.group(lo, hi, per, reach); out.append(f"{per} skins, {reach}u: {g.max() + 1} models {time.time() - t:.2f}s")
t = time.time(); s.content.search("brick"); b = time.time() - t; t = time.time(); s.content.search("snow"); c = time.time() - t
print(f"{s.map.name}: {len(s.tiles)} tiles, load {a:.2f}s | " + " | ".join(out) + f" | search first {b:.2f}s, then {c:.3f}s")
