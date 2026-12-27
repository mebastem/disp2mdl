"""Exports a small map into temporary folders and checks that nobody else's files are ever lost.   check_export_files.py map.bsp"""
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path[:0] = [str(Path(__file__).parents[1]), str(Path(__file__).parent)]
import readmdl
from disp2mdl import bake, export, session


def main():
    s = session.Session(sys.argv[1]); names = len(set(s.material_index)); ok = lambda n, c, x="": print("ok  " if c else "FAIL", n, x)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp); game = tmp / "cstrike"; record = {}; shelf = lambda: export.Shelf(record, lambda r: None)
        base = {"folder": str(tmp / "out"), "name": "My Map!", "entity": "remec", "game": str(game), "sizes": [bake.skin_size(t, 32, 64) for t in s.tiles],
                "leftOut": [], "maxTiles": 8, "maxExtent": 8192, "light": 1.0, "materials": [None] * names}
        def go(**k):
            j = export.Job(s, {**base, **k}, shelf()); j.start(); j.join(); return j
        files = lambda d: sorted(p.name for p in d.rglob("*") if p.is_file())
        theirs = game / "models/my_map/disp01.mdl"; theirs.parent.mkdir(parents=True); theirs.write_bytes(b"somebody's work")
        try: go(); ok("a clash is reported", False)
        except export.Taken as e: ok("a clash is reported before anything is written", e.files == [theirs] and not (tmp / "out").exists() and theirs.read_bytes() == b"somebody's work")
        a = go(replace=True); r = a.state["result"]; ok("replace works", r and not a.state["error"], a.state["error"] or "")
        kept = list((tmp / "out").glob("replaced */game/models/my_map/disp01.mdl")); ok("the old file was kept", len(kept) == 1 and kept[0].read_bytes() == b"somebody's work" and r["replaced"])
        out, big = tmp / "out/models/my_map", r["models"]; ok("same models in both places", files(out) == files(game / "models/my_map") == a.files and all((out / f).read_bytes() == (game / "models/my_map" / f).read_bytes() for f in a.files), f"{big} models")
        ok("map and wad", {"my_map_displacements.map", "lprobe.wad"} <= {p.name for p in (tmp / "out").iterdir()} and (tmp / "out/my_map_displacements.map").read_text().count("remec_lit_model") == big)
        mine = out / "disp99.mdl"; mine.write_bytes(b"x")
        b = go(maxTiles=64); ok("exporting again needs no question and clears its own leftovers", b.state["result"]["models"] < big and files(out) == b.files + ["disp99.mdl"] and not b.state["result"]["replaced"], f"{b.state['result']['models']} models")
        (out / "disp00.mdl").write_bytes(b"edited by hand")
        try: go(maxTiles=64); ok("a model changed by hand is protected", False)
        except export.Taken as e: ok("a model changed by hand is protected", e.files == [out / "disp00.mdl"])
        c = go(maxTiles=64, entity="sprite", replace=True, folder=str(tmp / "two"), game=None, leftOut=list(range(5, len(s.tiles))), light=2.0)
        m = readmdl.read((tmp / "two/models/my_map/disp00.mdl").read_bytes()); text = (tmp / "two/my_map_displacements.map").read_text()
        ok("left-out displacements stay out", c.state["result"]["skins"] == 5 and sum(len(readmdl.read(p.read_bytes()).textures) for p in (tmp / "two/models/my_map").iterdir()) == 5)
        ok("env_sprite, no wad", "remec" not in text and '"classname" "env_sprite"' in text and not (tmp / "two/lprobe.wad").exists())
        raw = s.bake(0, *base["sizes"][0], 8, 2.0, None); ok("the light setting reaches the model", any(t.idx == raw[772:] and t.pal == raw[4:772] for p in (tmp / "two/models/my_map").iterdir() for t in readmdl.read(p.read_bytes()).textures))
        try: go(leftOut=list(range(len(s.tiles)))); ok("nothing to export", False)
        except export.ExportError as e: ok("nothing to export", True, str(e))
        with open(tmp / "two/models/my_map/disp00.mdl", "rb"):          # like a game that has the model open
            d = go(maxTiles=64, entity="sprite", folder=str(tmp / "two"), game=None, leftOut=list(range(5, len(s.tiles))))
        ok("a model that is in use gives a plain message", d.state["error"] and "close it" in d.state["error"], (d.state["error"] or "none").replace(str(tmp), "…"))
        (tmp / "blocked").write_text("a file"); e = go(folder=str(tmp / "blocked"), game=None); ok("an impossible folder gives a plain message", e.state["error"], (e.state["error"] or "").replace(str(tmp), "…"))
        left = [p for p in tmp.rglob("*.part")]; ok("no half-written files left", not left, left or "")
    s.close()


if __name__ == "__main__":
    main()
