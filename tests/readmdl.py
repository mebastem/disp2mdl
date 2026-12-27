"""A studio model reader for the tests. Written on its own, so a mistake in mdl.py can't hide in here."""
import struct
from types import SimpleNamespace as Obj

import numpy as np


def read(data):
    g = lambda f, o: struct.unpack_from("<" + f, data, o)
    assert data[:4] == b"IDST" and g("i", 4)[0] == 10 and g("i", 72)[0] == len(data), "header"
    m = Obj(name=data[8:72].split(b"\0")[0].decode(), box=np.array(g("12f", 88)).reshape(4, 3), size=len(data))
    nseq, seq = g("2i", 164); m.sequences = nseq
    m.seq_box = np.array(g("6f", seq + 96)).reshape(2, 3)
    nt, ti, tdata, nref, nfam, refs = g("6i", 180)
    ref = g(f"{nref}h", refs)
    m.textures = []
    for i in range(nt):
        flags, w, h, at = g("4i", ti + 80 * i + 64)
        assert at >= tdata and at + w * h + 768 <= len(data), "texture outside the file"
        m.textures.append(Obj(name=data[ti + 80 * i:][:64].split(b"\0")[0].decode(), flags=flags, w=w, h=h,
                              idx=data[at:at + w * h], pal=data[at + w * h:at + w * h + 768]))
    nb, bi = g("2i", 204)
    m.parts, end = [], 0
    for b in range(nb):
        nm, base, mi = g("3i", bi + 76 * b + 64)
        assert nm == 1 and base == 1
        nmesh, meshes, nv, vinfo, vi, nn, ninfo, ni = g("8i", mi + 72)
        assert not any(data[vinfo:vinfo + nv]) and not any(data[ninfo:ninfo + nn]), "bone number"
        V, N = np.frombuffer(data, "<f4", nv * 3, vi).reshape(-1, 3), np.frombuffer(data, "<f4", nn * 3, ni).reshape(-1, 3)
        part, used = Obj(verts=V, normals=N, meshes=[]), 0
        for k in range(nmesh):
            nt_, at, skin, mn, _ = g("5i", meshes + 20 * k)
            tris, words = [], at
            while (c := g("h", at)[0]):
                q = np.frombuffer(data, "<i2", abs(c) * 4, at + 2).reshape(-1, 4)
                i = np.arange(abs(c) - 2)
                t = np.stack([0 * i, i + 1, i + 2], 1) if c < 0 else np.stack([i + i % 2, i + 1 - i % 2, i + 2], 1)
                tris.append(q[t]); at += 2 + 8 * abs(c)
            end, tris = max(end, at + 2), np.concatenate(tris).astype(int)
            assert len(tris) == nt_ and tris[..., 0].max() < nv and tris[..., 0].min() >= 0, "triangle count or vertex number"
            assert (tris[..., 1] >= used).all() and (tris[..., 1] < used + mn).all(), "normals not in mesh order"
            used += mn
            part.meshes.append(Obj(tris=tris, tex=m.textures[ref[skin]], normal=N[tris[0, 0, 1]], words=(at + 2 - words) // 2))
        assert used == nn
        m.parts.append(part)
    assert end <= tdata and bi + 76 * nb <= tdata and ti + 80 * nt <= tdata and refs + 2 * nref <= tdata, \
        "the engine frees everything after the texture data offset"
    return m
