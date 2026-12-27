"""VTF decoder (7.0-7.5): first frame, first face, as uint8 RGBA. No external tools."""
import struct

import numpy as np

# format id -> (name, bytes per pixel, or bytes per 4x4 block when negative)
FORMATS = {0: ("RGBA", 4), 1: ("ABGR", 4), 2: ("RGB", 3), 3: ("BGR", 3), 4: ("RGB565", 2), 5: ("I8", 1), 6: ("IA88", 2),
           8: ("A8", 1), 9: ("RGB", 3), 10: ("BGR", 3), 11: ("ARGB", 4), 12: ("BGRA", 4), 13: ("DXT1", -8),
           14: ("DXT3", -16), 15: ("DXT5", -16), 16: ("BGRX", 4), 17: ("BGR565", 2), 18: ("BGRX5551", 2),
           19: ("BGRA4444", 2), 20: ("DXT1", -8), 21: ("BGRA5551", 2), 22: ("UV88", 2), 24: ("RGBA16F", 8),
           25: ("RGBA16", 8)}
NO_ALPHA = {"RGB", "BGR", "RGB565", "I8", "BGRX", "BGR565", "BGRX5551", "UV88"}


class VtfError(Exception):
    pass


def _size(fmt, w, h):
    bpp = FORMATS[fmt][1]
    return ((w + 3) // 4) * ((h + 3) // 4) * -bpp if bpp < 0 else w * h * bpp


def _expand565(v):
    r, g, b = (v >> 11) & 31, (v >> 5) & 63, v & 31
    return np.stack([(r << 3) | (r >> 2), (g << 2) | (g >> 4), (b << 3) | (b >> 2)], -1).astype(np.int32)


def _dxt(raw, w, h, kind):
    bw, bh = (w + 3) // 4, (h + 3) // 4
    step = 8 if kind == "DXT1" else 16
    blocks = np.frombuffer(raw, np.uint8, bw * bh * step).reshape(-1, step)
    col = blocks[:, step - 8:]
    ends = col[:, :4].copy().view("<u2").astype(np.int32)
    c0, c1 = _expand565(ends[:, 0]), _expand565(ends[:, 1])
    three = (ends[:, 0] <= ends[:, 1]) if kind == "DXT1" else np.zeros(len(ends), bool)
    pal = np.empty((len(ends), 4, 4), np.uint8)
    pal[..., 3] = 255
    pal[:, 0, :3], pal[:, 1, :3] = c0, c1
    pal[:, 2, :3] = np.where(three[:, None], (c0 + c1) // 2, (2 * c0 + c1) // 3)
    pal[:, 3, :3] = np.where(three[:, None], 0, (c0 + 2 * c1) // 3)
    pal[three, 3, 3] = 0
    bits = col[:, 4:].copy().view("<u4")[:, 0]
    idx = (bits[:, None] >> (2 * np.arange(16, dtype=np.uint32))) & 3
    px = pal[np.arange(len(ends))[:, None], idx]
    if kind == "DXT3":
        a = blocks[:, :8].copy().view("<u8")[:, 0]
        px[..., 3] = ((a[:, None] >> (4 * np.arange(16, dtype=np.uint64))) & 15).astype(np.uint8) * 17
    elif kind == "DXT5":
        a0, a1 = blocks[:, 0].astype(np.int32), blocks[:, 1].astype(np.int32)
        k = np.arange(1, 7)
        eight = ((7 - k) * a0[:, None] + k * a1[:, None]) // 7
        j = np.arange(1, 5)
        six = np.concatenate([((5 - j) * a0[:, None] + j * a1[:, None]) // 5,
                              np.zeros((len(a0), 1), int), np.full((len(a0), 1), 255)], 1)
        table = np.concatenate([a0[:, None], a1[:, None], np.where((a0 > a1)[:, None], eight, six)], 1)
        packed = np.concatenate([blocks[:, 2:8], np.zeros((len(blocks), 2), np.uint8)], 1).copy().view("<u8")[:, 0]
        ai = ((packed[:, None] >> (3 * np.arange(16, dtype=np.uint64))) & np.uint64(7)).astype(np.int64)
        px[..., 3] = table[np.arange(len(ends))[:, None], ai]
    return px.reshape(bh, bw, 4, 4, 4).transpose(0, 2, 1, 3, 4).reshape(bh * 4, bw * 4, 4)[:h, :w]


def _pixels(raw, w, h, name):
    out = np.full((h, w, 4), 255, np.uint8)
    if name in ("RGBA", "ABGR", "RGB", "BGR", "ARGB", "BGRA", "BGRX"):
        a = np.frombuffer(raw, np.uint8, w * h * len(name)).reshape(h, w, len(name))
        for i, c in enumerate(name):
            if c != "X":
                out[..., "RGBA".index(c)] = a[..., i]
    elif name in ("I8", "A8"):
        a = np.frombuffer(raw, np.uint8, w * h).reshape(h, w)
        out[..., 3 if name == "A8" else slice(0, 3)] = a if name == "A8" else a[..., None]
    elif name in ("IA88", "UV88"):
        a = np.frombuffer(raw, np.uint8, w * h * 2).reshape(h, w, 2)
        if name == "IA88":
            out[..., :3], out[..., 3] = a[..., :1], a[..., 1]
        else:
            out[..., :2] = a
    elif name in ("RGB565", "BGR565"):
        rgb = _expand565(np.frombuffer(raw, "<u2", w * h).reshape(h, w).astype(np.int32))
        out[..., :3] = rgb if name == "BGR565" else rgb[..., ::-1]
    elif name in ("BGRX5551", "BGRA5551"):
        v = np.frombuffer(raw, "<u2", w * h).reshape(h, w)
        for i, s in enumerate((10, 5, 0)):
            out[..., i] = ((v >> s) & 31) * 255 // 31
        if name == "BGRA5551":
            out[..., 3] = (v >> 15) * 255
    elif name == "BGRA4444":
        v = np.frombuffer(raw, "<u2", w * h).reshape(h, w)
        for i, s in enumerate((8, 4, 0, 12)):
            out[..., i] = ((v >> s) & 15) * 17
    elif name == "RGBA16F":
        a = np.frombuffer(raw, "<f2", w * h * 4).reshape(h, w, 4).astype(np.float32)
        out[..., :3] = np.clip(np.nan_to_num(a[..., :3]), 0, 1) ** (1 / 2.2) * 255
    elif name == "RGBA16":
        a = np.frombuffer(raw, "<u2", w * h * 4).reshape(h, w, 4).astype(np.float32)
        out[..., :3] = np.clip(a[..., :3] / 4096.0, 0, 1) ** (1 / 2.2) * 255    # 4.12 fixed point, linear
    return out


def decode(data, max_size=1024, face=0):
    """Returns (uint8 RGBA array of the largest mip no bigger than max_size, has_alpha)."""
    if data[:4] != b"VTF\0" or len(data) < 64:
        raise VtfError("not a VTF file")
    major, minor, header = struct.unpack_from("<3I", data, 4)
    w, h, _, frames, _ = struct.unpack_from("<HHIHH", data, 16)
    fmt = struct.unpack_from("<i", data, 52)[0]
    mips = data[56]
    low_fmt, low_w, low_h = struct.unpack_from("<iBB", data, 57)
    depth = struct.unpack_from("<H", data, 63)[0] if minor >= 2 else 1
    if fmt not in FORMATS:
        raise VtfError(f"texture format {fmt} isn't supported")
    offset = header + (_size(low_fmt, low_w, low_h) if low_fmt in FORMATS and low_w and low_h else 0)
    if minor >= 3:
        for i in range(struct.unpack_from("<I", data, 68)[0]):
            tag, value = struct.unpack_from("<II", data, 80 + 8 * i)
            if tag & 0xFFFFFF == 0x30:
                offset = value
    flags = struct.unpack_from("<I", data, 20)[0]
    dims = [(max(1, w >> m), max(1, h >> m)) for m in range(max(mips, 1))]
    level = next((m for m, d in enumerate(dims) if max(d) <= max_size), len(dims) - 1)
    size = [_size(fmt, *d) for d in dims]
    per_mip = max(frames, 1) * max(depth, 1)
    if flags & 0x4000:                                  # cube map: count the faces that are really stored
        per_mip *= max(1, round((len(data) - offset) / max(1, sum(size) * per_mip)))
    offset += sum(size[level + 1:]) * per_mip           # smallest mip first
    offset += size[level] * face
    raw = data[offset:offset + size[level]]
    if len(raw) < size[level]:
        raise VtfError("the texture file is cut short")
    name, bpp = FORMATS[fmt]
    img = _dxt(raw, *dims[level], name) if bpp < 0 else _pixels(raw, *dims[level], name)
    return img, name not in NO_ALPHA and bool((img[..., 3] < 255).any())
