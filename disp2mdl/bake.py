"""Bakes one displacement into one GoldSrc skin: textures, blend, detail and VRAD light, then 8-bit palette.

This is the only place colours are decided. The app's GoldSrc view shows these exact pixels.
"""
import math

import numpy as np
from PIL import Image

LINEAR = np.where(np.arange(256) <= 10.31475, np.arange(256) / 255 / 12.92,
                  ((np.arange(256) / 255 + 0.055) / 1.055) ** 2.4).astype(np.float32)
SKIN_MIN, MASK_KEY = 16, (0, 0, 255)


_STEPS = 8191                       # curves are tabulated over sqrt(x), which keeps the dark end precise
_AXIS = np.linspace(0, 1, _STEPS + 1) ** 2
_ENCODE = np.where(_AXIS <= 0.0031308, _AXIS * 12.92, 1.055 * _AXIS ** (1 / 2.4) - 0.055).astype(np.float32)
_POWER = (_AXIS ** (1 / 2.2)).astype(np.float32)


def _curve(table, x):
    return table[(np.sqrt(np.clip(x, 0, 1)) * _STEPS + 0.5).astype(np.int32)]


def encode(x):
    """Linear light -> display value (sRGB)."""
    return _curve(_ENCODE, x)


def pow2(x, lo, hi):
    return int(min(hi, max(lo, 2 ** round(math.log2(max(x, 1))))))


def skin_size(tile, units_per_pixel, max_size):
    n = tile["n"]
    return tuple(max(pow2(tile[k] / units_per_pixel, SKIN_MIN, max_size), n) for k in ("len_x", "len_y"))


def triangle_weights(X, Y, n):
    """Grid vertex indices (3, ...) and weights (3, ...) at params X, Y, on Source's alternating triangulation."""
    gx, gy = np.clip(X * n, 0, n), np.clip(Y * n, 0, n)
    ix, iy = np.minimum(gx.astype(np.int32), n - 1), np.minimum(gy.astype(np.int32), n - 1)
    fx, fy = (gx - ix).astype(np.float32), (gy - iy).astype(np.float32)
    v00 = iy * (n + 1) + ix
    v10, v01, v11 = v00 + 1, v00 + n + 1, v00 + n + 2
    even = (ix + iy) % 2 == 0
    low, right = fx + fy <= 1, fx >= fy
    idx = np.stack([np.where(even & ~low, v11, v00), np.where(even | right, v10, v01),
                    np.where(even, v01, v11)])
    w = np.stack([np.where(even, np.where(low, 1 - fx - fy, fx + fy - 1), np.where(right, 1 - fx, 1 - fy)),
                  np.where(even, np.where(low, fx, 1 - fy), np.where(right, fx - fy, fy - fx)),
                  np.where(even, np.where(low, fy, 1 - fx), np.where(right, fy, fx))])
    return idx, w


# Images and colours are kept as separate channels, (channel, ...): numpy is several times faster that way.
def interpolate(grid, idx, w):
    """Per-vertex values (y, x) or (y, x, channel) at the points of triangle_weights -> (...) or (channel, ...)"""
    if grid.ndim == 2:
        g = grid.ravel().astype(np.float32)
        return g[idx[0]] * w[0] + g[idx[1]] * w[1] + g[idx[2]] * w[2]
    return np.stack([interpolate(grid[..., k], idx, w) for k in range(grid.shape[2])])


def bilinear(img, s, t, wrap=True, channels=3):
    """The first channels of a float32 image (channel, y, x) at texel coordinates s, t (texel centres at .5)."""
    h, w = img.shape[1:]
    s, t = s - 0.5, t - 0.5
    x0, y0 = np.floor(s), np.floor(t)
    fx, fy = s - x0, t - y0
    x0, y0 = x0.astype(np.int32), y0.astype(np.int32)
    x1, y1 = x0 + 1, y0 + 1
    if not wrap:
        x0, x1, y0, y1 = np.clip(x0, 0, w - 1), np.clip(x1, 0, w - 1), np.clip(y0, 0, h - 1), np.clip(y1, 0, h - 1)
    elif w & (w - 1) or h & (h - 1):
        x0, x1, y0, y1 = x0 % w, x1 % w, y0 % h, y1 % h
    else:
        x0, x1, y0, y1 = x0 & (w - 1), x1 & (w - 1), y0 & (h - 1), y1 & (h - 1)
    y0, y1 = y0 * w, y1 * w
    at = y0 + x0, y0 + x1, y1 + x0, y1 + x1
    out = np.empty((channels, *s.shape), np.float32)
    for k in range(channels):
        plane = img[k].ravel()
        top, low = plane.take(at[0]), plane.take(at[2])
        top += (plane.take(at[1]) - top) * fx
        low += (plane.take(at[3]) - low) * fx
        low -= top
        low *= fy
        np.add(top, low, out[k])
    return out


class Sampler:
    """Samples a material's layers for one tile at the right mip level, seamless (triplanar) or by texture axes."""

    def __init__(self, tile, mat, idx, w, pixels):
        self.tile, self.mat = tile, mat
        self.per_px = 1.0 / np.array(pixels, float)
        if mat.seamless:
            pos = interpolate(tile["pos"], idx, w) * mat.seamless
            nrm = interpolate(tile["normals"], idx, w)
            weight = nrm ** 2
            weight /= np.maximum(weight[0] + weight[1] + weight[2], 1e-6)
            self.planes = [(pos[a], pos[b], weight[k]) for k, (a, b) in enumerate(((2, 1), (0, 2), (0, 1))) if weight[k].any()]
            self.span = np.array([tile["len_x"], tile["len_y"]]) * mat.seamless
        else:
            uv = tile["tex_uv"] / np.array(tile["tex_size"], float)
            self.planes = [(*interpolate(uv - np.floor(uv.min((0, 1))), idx, w), None)]
            self.span = np.array([np.linalg.norm(uv[0, -1] - uv[0, 0]), np.linalg.norm(uv[-1, 0] - uv[0, 0])])

    def __call__(self, layer, transform=None, scale=(1.0, 1.0), raw=False, channels=3):
        h, w = layer.pixels.shape[:2]
        m = np.eye(2, 3) if transform is None else np.asarray(transform)
        m = (np.diag(scale) @ m).astype(np.float32)
        stretch = max(np.abs(np.linalg.svd(m[:, :2], compute_uv=False)).max(), 1e-6)
        texels = max((self.span * self.per_px).max() * stretch * max(w, h), 1e-6)
        img = layer.floats(int(math.log2(max(texels, 1))), None if raw else LINEAR)
        size = (img.shape[2], img.shape[1])
        out = 0
        for u, v, weight in self.planes:
            s = (u * m[0, 0] + v * m[0, 1] + m[0, 2]) * size[0]
            t = (u * m[1, 0] + v * m[1, 1] + m[1, 2]) * size[1]
            px = bilinear(img, s, t, channels=channels)
            out = out + (px if weight is None else px * weight)
        return out


def light_factor(light):
    """Brightness multiplier (on display-encoded colour) for a linear lightmap value: light ** (1 / 2.2), at most 2.
    Checked against engine-rendered cube maps in tests/check_against_engine.py."""
    return 2 * _curve(_POWER, light / 2 ** 2.2)


def shade(tile, mat, X, Y, pixels, light_scale=1.0):
    """Display-encoded colour (3, ...) in 0..1 and coverage (...) at tile params X, Y."""
    idx, w = triangle_weights(X, Y, tile["n"])
    sample = Sampler(tile, mat, idx, w, pixels)
    color, cover = sample(mat.base, mat.transform), None
    if mat.mode == "masked":
        cover = sample(mat.base, mat.transform, raw=True, channels=4)[3]
    if mat.base2 is not None:
        blend = interpolate(tile["alpha"], idx, w)
        if mat.modulate is not None:
            m = sample(mat.modulate, mat.mod_transform, raw=True, channels=2)
            lo, hi = np.clip(m[1] - m[0], 0, 1), np.clip(m[1] + m[0], 0, 1)
            t = np.clip((blend - lo) / np.maximum(hi - lo, 1e-5), 0, 1)
            blend = t * t * (3 - 2 * t)
        color = color + (sample(mat.base2, mat.transform) - color) * blend
    if mat.detail is not None:
        d = sample(mat.detail, mat.transform, mat.detail_scale, raw=mat.detail_mode == 0, channels=4)
        k = mat.detail_strength
        if mat.detail_mode == 0:
            color = color * (1 + (2 * d[:3] - 1) * k)
        elif mat.detail_mode == 1:
            color = color + d[:3] * k
        else:
            color = color + (d[:3] - color) * (d[3] * k)
    out = encode(color) * np.asarray(mat.tint, np.float32).reshape(3, *[1] * X.ndim)
    lm = tile["lightmap"]
    if lm is not None and not mat.unlit:
        h, w_ = lm.shape[:2]
        light = bilinear(np.moveaxis(lm, 2, 0).astype(np.float32), X * (w_ - 1) + 0.5, Y * (h - 1) + 0.5, wrap=False)
        out = out * light_factor(light * light_scale)
    return np.clip(out, 0, 1), cover


def bake(tile, mat, width, height, border=8, light_scale=1.0, supersample=2):
    """Returns (palette indices HxW uint8, palette 256x3 uint8). Index 255 is transparent on masked skins."""
    ss = supersample
    px, py = min(border, width // 8), min(border, height // 8)
    # the outer texels repeat the edge, so filtering never bleeds in from the opposite side
    x = np.clip((np.arange(width * ss) + 0.5 - px * ss) / ((width - 2 * px) * ss), 0, 1)
    y = np.clip((np.arange(height * ss) + 0.5 - py * ss) / ((height - 2 * py) * ss), 0, 1)
    rgb = np.empty((height, width, 3), np.uint8)
    masked = mat.mode == "masked"
    solid = np.ones((height, width), bool)
    strip = max(1, 32768 // (width * ss * ss))          # rows at a time: small enough to stay in the CPU cache
    for r in range(0, height, strip):
        X, Y = np.meshgrid(x.astype(np.float32), y[r * ss:(r + strip) * ss].astype(np.float32))
        c, cover = shade(tile, mat, X, Y, ((width - 2 * px) * ss, (height - 2 * py) * ss), light_scale)
        box = lambda a: a.reshape(-1, ss, width, ss).mean((1, 3))
        for k in range(3):
            rgb[r:r + strip, :, k] = box(c[k]) * 255
        if masked:
            solid[r:r + strip] = box(cover) >= 0.5
    img = Image.fromarray(rgb, "RGB")
    q = img.quantize(255 if masked else 256, Image.Quantize.MEDIANCUT, dither=Image.Dither.FLOYDSTEINBERG)
    pal = np.array((q.getpalette() + [0] * 768)[:768], np.uint8).reshape(256, 3)
    idx = np.array(q, np.uint8)
    if masked:
        pal[255] = MASK_KEY
        idx[~solid] = 255
    return idx, pal


def smooth_normals(tiles):
    """Per-vertex normals for every tile, averaged across tiles that share an edge."""
    where, acc = [], []
    for t in tiles:
        p, n = t["pos"], t["n"]
        nrm = np.zeros_like(p)
        a, b, c, d = p[:-1, :-1], p[:-1, 1:], p[1:, 1:], p[1:, :-1]
        q = np.cross(c - a, d - b)
        q *= np.where((q @ t["normal"]) < 0, -1, 1)[..., None]
        for ys, xs in ((slice(0, n), slice(0, n)), (slice(0, n), slice(1, None)),
                       (slice(1, None), slice(1, None)), (slice(1, None), slice(0, n))):
            nrm[ys, xs] += q
        where.append(np.round(p.reshape(-1, 3) * 4).astype(np.int64))
        acc.append(nrm.reshape(-1, 3))
    if not tiles:
        return
    _, inv = np.unique(np.concatenate(where), axis=0, return_inverse=True)
    inv, acc = inv.reshape(-1), np.concatenate(acc)
    total = np.stack([np.bincount(inv, acc[:, k]) for k in range(3)], 1)[inv]
    # a tile folded against its neighbour keeps its own direction instead of averaging to nothing
    own = np.repeat(np.stack([t["normal"] for t in tiles]), [(t["n"] + 1) ** 2 for t in tiles], 0)
    length = np.linalg.norm(total, axis=1, keepdims=True)
    total = np.where(length > 1e-3, total / np.maximum(length, 1e-9), own)
    at = 0
    for t in tiles:
        k = (t["n"] + 1) ** 2
        t["normals"] = total[at:at + k].reshape(t["pos"].shape)
        at += k
