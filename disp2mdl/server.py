"""Local web server behind the window. Listens on this PC only, and every call needs the window's own key."""
import hashlib
import io
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import unquote

from flask import Flask, Response, abort, jsonify, request
from PIL import Image

from . import bsp, content, export
from .session import Session

WEB = Path(__file__).parent / "web"
DATA = Path(os.environ.get("DISP2MDL_DATA") or Path(os.environ.get("LOCALAPPDATA", Path.home())) / "disp2mdl")
KEY = secrets.token_urlsafe(24)
MAX_UPLOAD = 1 << 30

app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD


class State:
    session = None
    progress = {"stage": "", "error": None, "busy": False, "opened": 0}
    lock = threading.Lock()
    job = None
    uploads = tempfile.TemporaryDirectory(prefix="disp2mdl_", ignore_cleanup_errors=True)


@app.before_request
def guard():
    host = request.host.rsplit(":", 1)[0]
    if host not in ("127.0.0.1", "localhost"):
        abort(403)
    if request.path.startswith("/api/") and not secrets.compare_digest(request.headers.get("X-Key", ""), KEY):
        abort(403)


@app.after_request
def no_cache(r):
    r.headers["Cache-Control"] = "no-store"
    return r


@app.errorhandler(bsp.BspError)
def bad_map(e):
    return jsonify(error=str(e)), 400


@app.get("/")
def index():
    return Response((WEB / "index.html").read_text("utf-8").replace("%KEY%", KEY), mimetype="text/html")


@app.get("/web/<path:name>")
def web(name):
    p = (WEB / name).resolve()
    if WEB.resolve() not in p.parents or not p.is_file():
        abort(404)
    kinds = {".js": "text/javascript", ".css": "text/css", ".woff2": "font/woff2", ".svg": "image/svg+xml"}
    return Response(p.read_bytes(), mimetype=kinds.get(p.suffix, "application/octet-stream"))


# ------------------------------------------------------------------ choosing a map
def load_json(path, default):
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return default


def save_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value), "utf-8")
    tmp.replace(path)


def list_maps():
    recent = load_json(DATA / "recent.json", {})
    found = {}
    for g in content.installed_games():
        for sub in ("maps", "maps/workshop", "download/maps"):
            for p in (g.folder / sub).glob("*.bsp"):
                found[str(p)] = g.title
    for lib in content.steam_libraries():
        for p in lib.glob("steamapps/workshop/content/730/*/*.bsp"):
            found[str(p)] = "CS:GO workshop"
    for p in recent:
        if p not in found and Path(p).is_file():
            found[p] = "Your files"
    out = []
    for p, game in found.items():
        try:
            n = bsp.count_displacements(p)
            st = os.stat(p)
        except (bsp.BspError, OSError):
            continue
        out.append({"path": p, "name": Path(p).stem, "game": game, "displacements": n, "size": st.st_size,
                    "modified": st.st_mtime, "opened": recent.get(p, 0)})
    return out


@app.get("/api/maps")
def maps():
    return jsonify(list_maps())


@app.post("/api/open")
def open_map():
    body = request.get_json()
    path, folders = Path(body["path"]), body.get("folders") or []
    if path.suffix.lower() != ".bsp" or not path.is_file():
        return jsonify(error="That file isn't a .bsp map."), 400
    with State.lock:
        if State.progress["busy"]:
            return jsonify(error="A map is already opening."), 409
        if exporting():
            return jsonify(error="An export is still running."), 409
        State.progress = {"stage": "Starting", "error": None, "busy": True, "opened": State.progress["opened"]}

    def work():
        p = State.progress
        try:
            s = Session(path, folders, lambda text: p.update(stage=text))
            old, State.session = State.session, s
            if old:
                old.close()
            if State.uploads.name not in str(path):
                recent = load_json(DATA / "recent.json", {})
                recent[str(path)] = time.time()
                save_json(DATA / "recent.json", dict(sorted(recent.items(), key=lambda kv: -kv[1])[:50]))
            p["opened"] += 1
            threading.Thread(target=s.content.search, args=("",), daemon=True).start()     # index material names early
        except bsp.BspError as e:
            p["error"] = str(e)
        except Exception as e:
            app.logger.exception("could not open %s", path)
            p["error"] = f"This map could not be read ({type(e).__name__}: {e})."
        finally:
            p["busy"] = False
    threading.Thread(target=work, daemon=True).start()
    return jsonify(ok=True)


@app.get("/api/progress")
def progress():
    return jsonify(State.progress)


@app.post("/api/upload")
def upload():
    """A map dropped onto the window: browsers hand over the bytes, not the location."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", unquote(request.headers.get("X-Name", "map.bsp")))[-120:]
    if not name.lower().endswith(".bsp"):
        return jsonify(error="That file isn't a .bsp map."), 400
    path = Path(State.uploads.name) / name
    with open(path, "wb") as f:
        while chunk := request.stream.read(1 << 20):
            f.write(chunk)
    return jsonify(path=str(path))


@app.post("/api/browse")
def browse():
    b = request.get_json()
    call = f"askdirectory(title={str(b.get('title') or 'Choose a game folder')!r})" if b.get("folder") else \
        "askopenfilename(title='Choose a Source map', filetypes=[('Source map', '*.bsp')])"
    code = ("import tkinter as t, tkinter.filedialog as f, sys; r=t.Tk(); r.withdraw(); r.attributes('-topmost', 1);"
            f"sys.stdout.reconfigure(encoding='utf-8'); print(f.{call})")
    out = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, encoding="utf-8")
    return jsonify(path=out.stdout.strip())


# ------------------------------------------------------------------ the open map
def session():
    if State.session is None:
        abort(409)
    return State.session


@app.get("/api/map")
def map_data():
    return Response(session().payload, mimetype="application/octet-stream")


@app.get("/api/texture")
def texture():
    layer = session().layers.get(request.args["key"])
    if layer is None:
        abort(404)
    h, w = layer.pixels.shape[:2]
    return Response(layer.pixels.tobytes(), mimetype="application/octet-stream", headers={"X-Width": w, "X-Height": h})


@app.get("/api/skin")
def skin():
    a, s = request.args, session()
    i, w, h = int(a["tile"]), int(a["w"]), int(a["h"])
    if not (0 <= i < len(s.tiles) and w in (16, 32, 64, 128, 256, 512) and h in (16, 32, 64, 128, 256, 512)):
        abort(400)
    data = s.bake(i, w, h, 8, min(max(float(a.get("light", 1)), 0.1), 4.0), a.get("material") or None)
    return Response(data, mimetype="application/octet-stream")


@app.post("/api/group")
def group():
    b = request.get_json()
    return jsonify(session().group(b["leftOut"], min(max(int(b["maxTiles"]), 1), 100), min(max(float(b["maxExtent"]), 256), 32768)))


@app.get("/api/material")
def one_material():
    return jsonify(session().describe(request.args["name"]))


@app.get("/api/materials")
def find_materials():
    return jsonify(session().content.search(request.args.get("q", "")))


@app.get("/api/thumb")
def thumb():
    m = session().material(request.args["name"])
    im = Image.fromarray(m.base.pixels[..., :3]).resize((96, 96), Image.Resampling.BILINEAR)
    if m.base2 is not None:             # blends show both textures, split on the diagonal
        other = Image.fromarray(m.base2.pixels[..., :3]).resize((96, 96), Image.Resampling.BILINEAR)
        mask = Image.new("L", (96, 96))
        mask.putdata([255 if x + y > 95 else 0 for y in range(96) for x in range(96)])
        im.paste(other, mask=mask)
    out = io.BytesIO()
    im.save(out, "JPEG", quality=85)
    return Response(out.getvalue(), mimetype="image/jpeg")


def project_file():
    m = session().map
    return DATA / "projects" / f"{m.name}-{hashlib.sha1(m.data).hexdigest()[:12]}.json"


@app.route("/api/project", methods=["GET", "PUT"])
def project():
    path = project_file()
    if request.method == "PUT":
        save_json(path, request.get_json())
        return jsonify(ok=True)
    return jsonify(load_json(path, None))


# ------------------------------------------------------------------ export
def exporting():
    return State.job is not None and State.job.state["busy"]


def export_settings():
    return {"entity": "remec", "game": None, "maps": {}, **load_json(DATA / "export.json", {})}


@app.get("/api/export/options")
def export_options():
    """Where this map went last time, or a sensible first suggestion."""
    m, saved, games = session().map, export_settings(), export.goldsrc_games()
    documents = Path.home() / "Documents"
    first = {"folder": str((documents if documents.is_dir() else Path.home()) / "disp2mdl" / m.name), "name": export.clean_name(m.name)}
    game = saved["game"] if any(g["path"] == saved["game"] for g in games) else None
    return jsonify({**first, **saved["maps"].get(project_file().stem, {}), "entity": saved["entity"], "game": game, "games": games})


@app.post("/api/export")
def start_export():
    b, s = request.get_json(), session()
    game = b.get("game") or None
    if game and all(g["path"] != game for g in export.goldsrc_games()):
        abort(400)
    ok = (16, 32, 64, 128, 256, 512)
    sizes = [(int(w), int(h)) for w, h in b["sizes"]]
    if len(sizes) != len(s.tiles) or any(w not in ok or h not in ok for w, h in sizes) or b["entity"] not in export.ENTITIES:
        abort(400)
    o = {"folder": b["folder"].strip(), "name": b["name"], "entity": b["entity"], "game": game, "replace": bool(b.get("replace")),
         "sizes": sizes, "leftOut": [int(i) for i in b["leftOut"]], "materials": [m or None for m in b["materials"]],
         "maxTiles": min(max(int(b["maxTiles"]), 1), 100), "maxExtent": min(max(float(b["maxExtent"]), 256), 32768),
         "light": min(max(float(b["light"]), 0.1), 4.0)}
    with State.lock:
        if exporting():
            return jsonify(error="An export is already running."), 409
        written = DATA / "written.json"
        try:
            job = export.Job(s, o, export.Shelf(load_json(written, {}), lambda r: save_json(written, r)))
        except export.ExportError as e:
            return jsonify(error=str(e)), 400
        except export.Taken as e:
            folders = {}
            for p in e.files:
                folders[str(p.parent)] = folders.get(str(p.parent), 0) + 1
            return jsonify(taken=[{"folder": k, "files": n} for k, n in folders.items()])
        saved = export_settings()
        saved.update(entity=o["entity"], game=game)
        saved["maps"][project_file().stem] = {"folder": o["folder"], "name": job.name_}
        save_json(DATA / "export.json", saved)
        State.job = job
        job.start()
    return jsonify(ok=True)


@app.get("/api/export")
def export_progress():
    return jsonify(State.job.state if State.job else None)


@app.post("/api/export/cancel")
def cancel_export():
    if State.job:
        State.job.stop.set()
    return jsonify(ok=True)


@app.post("/api/export/show")
def show_export():
    done = State.job and State.job.state["result"]
    if not done:
        abort(409)
    os.startfile(done["folder"]) if os.name == "nt" else subprocess.Popen(["xdg-open", done["folder"]])
    return jsonify(ok=True)


@app.get("/api/folders")
def folders():
    return jsonify(session().folders)
