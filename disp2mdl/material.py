"""Turns a Source material into the few layers a displacement bake needs, and says so when it has to guess."""
import re
import threading
from dataclasses import dataclass, field

import numpy as np

from . import vtf
from .content import keyvalues

BLEND = {"worldvertextransition", "lightmapped_4wayblend", "multiblend", "worldtwotextureblend"}
EXACT = {"lightmappedgeneric", "worldvertextransition", "unlitgeneric", "vertexlitgeneric", "lightmappedreflective",
         "worldtwotextureblend", "decalmodulate", "unlittwotexture"}
UNLIT = {"unlitgeneric", "unlittwotexture", "sky"}


@dataclass
class Layer:
    path: str                       # vtf path, or flat:rrggbb
    pixels: np.ndarray              # uint8 RGBA
    alpha: bool = False
    mips: list = field(default=None, repr=False)
    decoded: dict = field(default_factory=dict, repr=False)

    def mip(self, level):
        """Box-filtered mip chain down to 4 texels, built on first use."""
        if self.mips is None:
            chain = [self.pixels]
            while min(chain[-1].shape[:2]) > 4:
                a = chain[-1].astype(np.uint16)
                h, w = a.shape[0] // 2, a.shape[1] // 2
                a = a[:h * 2, :w * 2]
                chain.append(((a[0::2, 0::2] + a[1::2, 0::2] + a[0::2, 1::2] + a[1::2, 1::2] + 2) // 4).astype(np.uint8))
            self.mips = chain
        return self.mips[min(max(level, 0), len(self.mips) - 1)]

    def floats(self, level, curve=None):
        """A mip as float32 (RGBA, y, x) in 0..1, colour channels decoded through a 256-entry curve if given."""
        self.mip(0)
        key = (min(max(level, 0), len(self.mips) - 1), curve is not None)
        if key not in self.decoded:
            px = self.mips[key[0]]
            px = np.moveaxis(px, 2, 0)
            out = np.ascontiguousarray(px, np.float32) / 255
            if curve is not None:
                out[:3] = curve[px[:3]]
            self.decoded[key] = out
        return self.decoded[key]


@dataclass
class Material:
    name: str
    shader: str = "?"
    base: Layer = None
    base2: Layer = None
    modulate: Layer = None          # $blendmodulatetexture
    detail: Layer = None
    detail_scale: tuple = (4.0, 4.0)
    detail_mode: int = 0
    detail_strength: float = 1.0
    seamless: float = 0.0
    transform: np.ndarray = field(default_factory=lambda: np.eye(2, 3))
    mod_transform: np.ndarray = field(default_factory=lambda: np.eye(2, 3))
    tint: tuple = (1.0, 1.0, 1.0)
    mode: str = "opaque"            # opaque | masked
    unlit: bool = False
    status: str = "ok"              # ok | approximate | missing
    note: str = ""


def _number(s, default=0.0):
    m = re.search(r"-?\d*\.?\d+(?:e-?\d+)?", s or "", re.I)
    return float(m.group()) if m else default


def _color(s):
    v = [float(x) for x in re.findall(r"-?\d*\.?\d+", s or "")][:3]
    if len(v) == 1:
        v *= 3
    if len(v) != 3:
        return (1.0, 1.0, 1.0)
    return tuple(x / 255 for x in v) if "{" in s else tuple(v)


def _transform(s):
    """'center .5 .5 scale 1 1 rotate 0 translate 0 0' -> 2x3 matrix on normalised texture coordinates."""
    if not s:
        return np.eye(2, 3)
    get = lambda key, n, d: ([float(x) for x in m.group(1).split()] if (m := re.search(
        key + r"\s+(" + r"\s+".join([r"-?\d*\.?\d+"] * n) + ")", s)) else d)
    c, sc = get("center", 2, [.5, .5]), get("scale", 2, None) or get("scale", 1, [1.0]) * 2
    rot, tr = np.radians(get("rotate", 1, [0.0])[0]), get("translate", 2, [0.0, 0.0])
    r = np.array([[np.cos(rot), -np.sin(rot)], [np.sin(rot), np.cos(rot)]]) @ np.diag(sc)
    return np.concatenate([r, (np.array(c) - r @ c + tr)[:, None]], 1)


def flat(rgb):
    px = np.full((16, 16, 4), 255, np.uint8)
    px[..., :3] = np.clip(np.round(np.asarray(rgb) * 255), 0, 255)
    return Layer("flat:%02x%02x%02x" % tuple(px[0, 0, :3]), px)


class Materials:
    def __init__(self, content, map_name):
        self.content, self.map_name = content, map_name
        self.textures, self.lock = {}, threading.Lock()

    def vmt(self, name, depth=0):
        """(shader, {param: value}) with patches followed, or None."""
        data = self.content.read(f"materials/{name}.vmt")
        if data is None or depth > 8:
            return None
        root = [(k, v) for k, v in keyvalues(data.decode("utf-8", "replace")) if isinstance(v, list)]
        if not root:
            return None
        shader, body = root[0]
        params = {k: v for k, v in body if isinstance(v, str)}
        if shader == "patch":
            inc = params.get("include", "").lower().replace("\\", "/").removeprefix("materials/").removesuffix(".vmt")
            parent = self.vmt(inc, depth + 1)
            if parent is None:
                return None
            shader, params = parent[0], dict(parent[1])
            for k, v in body:
                if k in ("insert", "replace") and isinstance(v, list):
                    params.update({a: b for a, b in v if isinstance(b, str)})
        return shader, params

    def find(self, name):
        found = self.vmt(name)
        if found is None:
            # VBSP makes maps/<map>/<material>_x_y_z copies for cube maps; fall back to the original
            m = re.match(r"maps/[^/]+/(.+?)(?:_-?\d+){3}$", name)
            found = self.vmt(m.group(1)) if m else None
        return found

    def texture(self, value):
        path = re.sub("/+", "/", value.lower().replace("\\", "/")).strip("/ ").removesuffix(".vtf")
        with self.lock:
            if path not in self.textures:
                data = self.content.read(f"materials/{path}.vtf") if path else None
                layer = None
                if data:
                    try:
                        layer = Layer(path, *vtf.decode(data))
                    except (vtf.VtfError, ValueError, IndexError):
                        pass
                self.textures[path] = layer
            return self.textures[path]

    def load(self, name, reflectivity=(0.5, 0.5, 0.5)):
        average = tuple(max(0.0, c) ** (1 / 2.2) for c in reflectivity)
        found = self.find(name)
        if found is None:
            return Material(name, base=flat(average), status="missing",
                            note="Material file not found. Using its average colour from the map.")
        shader, p = found
        mat = Material(name, shader, unlit=shader in UNLIT)
        notes = []
        tex = lambda key: self.texture(p[key]) if p.get(key) and not p[key].lower().startswith(("env_cubemap", "_rt_")) else None
        mat.base = tex("$basetexture")
        if mat.base is None and p.get("$basetexture") and not p["$basetexture"].startswith("_rt_"):
            mat.status = "missing"
            notes.append(f"Texture {p['$basetexture']} not found.")
        if mat.base is None:
            source = next((k for k in ("$refracttinttexture", "$basetexture2", "%tooltexture") if tex(k)), None)
            if source:
                mat.base = tex(source)
                notes.append("Showing the material's " + {"$refracttinttexture": "tint texture",
                             "$basetexture2": "second texture", "%tooltexture": "editor image"}[source] + " instead.")
            else:
                water = shader == "water" and p.get("$fogcolor")
                mat.base = flat(_color(p["$fogcolor"]) if water else average)
                notes.append("Using the water's fog colour." if water else "Using its average colour from the map.")
        if shader in BLEND:
            mat.base2 = tex("$basetexture2")
            if mat.base2 is None and p.get("$basetexture2"):
                mat.status = "missing"
                notes.append(f"Texture {p['$basetexture2']} not found, so there is no blend.")
            mat.modulate = tex("$blendmodulatetexture")
        mat.detail = tex("$detail")
        if mat.detail is not None:
            s = re.findall(r"-?\d*\.?\d+", p.get("$detailscale", "4")) or ["4"]
            mat.detail_scale = (float(s[0]), float(s[1] if len(s) > 1 else s[0]))
            mat.detail_mode = int(_number(p.get("$detailblendmode")))
            mat.detail_strength = _number(p.get("$detailblendfactor"), 1.0)
            if mat.detail_mode not in (0, 1, 2):
                mat.detail = None
        if _number(p.get("$seamless_scale")) > 0:
            mat.seamless = _number(p.get("$seamless_scale"))
        mat.transform = _transform(p.get("$basetexturetransform"))
        mat.mod_transform = _transform(p.get("$blendmasktransform"))
        tints = [_color(p[k]) for k in ("$color", "$color2") if p.get(k)]
        mat.tint = tuple(np.prod(tints, 0)) if tints else mat.tint
        if mat.base.alpha and (_number(p.get("$alphatest")) or _number(p.get("$translucent"))):
            mat.mode = "masked"
        if shader not in EXACT:
            label = {"water": "Water", "refract": "Refraction (glass or waterfall)",
                     "lightmapped_4wayblend": "A 4-way blend"}.get(shader, f"The {shader} shader")
            notes.insert(0, f"{label} can't be baked exactly.")
        if notes and mat.status == "ok":
            mat.status = "approximate"
        mat.note = " ".join(notes)
        return mat
