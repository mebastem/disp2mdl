// WebGL2 view. Draws the terrain twice from the same data: as Source shades it, and as GoldSrc will show it.
// GoldSrc = the real baked 8-bit skin once it has arrived, and until then the same maths at the same pixel size.

const TILE_W = 8;                       // texels per displacement in the data texture
const VERT_W = 1024;

const HEAD = `#version 300 es
precision highp float; precision highp int; precision highp sampler2D;`;

const TILE_VS = `${HEAD}
layout(location=0) in vec3 aPos; layout(location=1) in vec3 aGrid;
uniform mat4 uVP; out vec3 vPos; out vec2 vP; flat out int vTile;
void main() { vPos = aPos; vP = aGrid.xy; vTile = int(aGrid.z); gl_Position = uVP * vec4(aPos, 1.0); }`;

// Three programs from one source, so each pays only for its own work: 0 Source, 1 GoldSrc stand-in, 2 finished skin.
const tileShader = mode => `${HEAD}
#define MODE ${mode}
in vec3 vPos; in vec2 vP; flat in int vTile; out vec4 oColor;
uniform sampler2D uVerts, uNormals, uLight, uTiles, uBase, uBase2, uMod, uDetail, uSkin;
uniform int uPaint, uHas2, uHasMod, uDetailMode, uUnlit, uMasked;
uniform float uSeamless, uDetailStrength, uLightScale, uWire;
uniform vec3 uXf[2], uModXf[2], uTint; uniform vec2 uDetailScale, uLightSize;

vec4 tileData(int k) { return texelFetch(uTiles, ivec2(k, vTile), 0); }
vec4 vert(sampler2D s, int i) { return texelFetch(s, ivec2(i & ${VERT_W - 1}, i >> 10), 0); }

struct Point { vec2 uv; vec3 pos; vec3 weight; float alpha; };
Point at(vec2 p, vec4 t0, vec4 uvA, vec4 uvB) {
  int n = int(t0.y); vec2 g = clamp(p, 0., 1.) * t0.y; ivec2 c = min(ivec2(g), ivec2(n - 1)); vec2 f = g - vec2(c);
  int a = int(t0.x) + c.y * (n + 1) + c.x; ivec3 i; vec3 w;
  if (((c.x + c.y) & 1) == 0) {
    if (f.x + f.y <= 1.) { i = ivec3(a, a + 1, a + n + 1); w = vec3(1. - f.x - f.y, f.x, f.y); }
    else { i = ivec3(a + n + 2, a + 1, a + n + 1); w = vec3(f.x + f.y - 1., 1. - f.y, 1. - f.x); }
  } else if (f.x >= f.y) { i = ivec3(a, a + 1, a + n + 2); w = vec3(1. - f.x, f.x - f.y, f.y); }
  else { i = ivec3(a, a + n + 1, a + n + 2); w = vec3(1. - f.y, f.y - f.x, f.x); }
  vec4 v = vert(uVerts, i.x) * w.x + vert(uVerts, i.y) * w.y + vert(uVerts, i.z) * w.z;
  Point o; o.pos = v.xyz * uSeamless; o.alpha = v.w; o.weight = vec3(0);
  o.uv = mix(mix(uvA.xy, uvA.zw, p.x), mix(uvB.xy, uvB.zw, p.x), p.y);
  if (uSeamless > 0.) {
    vec3 m = vert(uNormals, i.x).xyz * w.x + vert(uNormals, i.y).xyz * w.y + vert(uNormals, i.z).xyz * w.z;
    o.weight = m * m; o.weight /= max(o.weight.x + o.weight.y + o.weight.z, 1e-6);
  }
  return o;
}
vec2 xf(vec3 m[2], vec2 uv) { return vec2(dot(m[0], vec3(uv, 1.)), dot(m[1], vec3(uv, 1.))); }
vec4 tap(sampler2D s, vec2 uv, vec3 m[2], vec2 k, vec2 dx, vec2 dy, float span) {
  uv = xf(m, uv) * k;
  if (span < 0.) return textureGrad(s, uv, (xf(m, dx) - vec2(m[0].z, m[1].z)) * k, (xf(m, dy) - vec2(m[0].z, m[1].z)) * k);
  vec2 size = vec2(textureSize(s, 0));
  return textureLod(s, uv, max(0., log2(span * max(size.x, size.y) * max(k.x, k.y) * length(m[0].xy))));
}
// span >= 0: texture coordinates covered by one skin pixel (fixed mip); span < 0: screen derivatives
vec4 layer(sampler2D s, Point p, vec3 m[2], vec2 k, vec3 dx, vec3 dy, float span) {
  if (uSeamless <= 0.) return tap(s, p.uv, m, k, dx.xy, dy.xy, span);
  return tap(s, p.pos.zy, m, k, dx.zy, dy.zy, span) * p.weight.x + tap(s, p.pos.xz, m, k, dx.xz, dy.xz, span) * p.weight.y
       + tap(s, p.pos.xy, m, k, dx.xy, dy.xy, span) * p.weight.z;
}
vec3 encode(vec3 c) { c = clamp(c, 0., 1.); return mix(1.055 * pow(c, vec3(1. / 2.4)) - .055, c * 12.92, lessThanEqual(c, vec3(.0031308))); }

vec4 shade(vec2 p, vec4 t0, vec4 lm, vec4 uvA, vec4 uvB, vec3 dx, vec3 dy, float span) {
  Point q = at(p, t0, uvA, uvB);
  vec4 b = layer(uBase, q, uXf, vec2(1), dx, dy, span); vec3 c = b.rgb;
  if (uHas2 == 1) {
    float a = clamp(q.alpha, 0., 1.);
    if (uHasMod == 1) {
      vec4 m = layer(uMod, q, uModXf, vec2(1), dx, dy, span);
      float lo = clamp(m.g - m.r, 0., 1.), hi = clamp(m.g + m.r, 0., 1.), t = clamp((a - lo) / max(hi - lo, 1e-5), 0., 1.);
      a = t * t * (3. - 2. * t);
    }
    c = mix(c, layer(uBase2, q, uXf, vec2(1), dx, dy, span).rgb, a);
  }
  if (uDetailMode >= 0) {
    vec4 d = layer(uDetail, q, uXf, uDetailScale, dx, dy, span);
    if (uDetailMode == 0) c *= 1. + (2. * d.rgb - 1.) * uDetailStrength;
    else if (uDetailMode == 1) c += d.rgb * uDetailStrength;
    else c = mix(c, d.rgb, d.a * uDetailStrength);
  }
  c = encode(c) * uTint;
  if (uUnlit == 0) {
    vec3 l = textureLod(uLight, (lm.xy + .5 + clamp(p, 0., 1.) * (lm.zw - 1.)) / uLightSize, 0.).rgb * uLightScale;
    c *= 2. * pow(clamp(l / 4.5948, 0., 1.), vec3(1. / 2.2));
  }
  return vec4(clamp(c, 0., 1.), uMasked == 1 ? b.a : 1.);
}
vec3 ramp(float t) { return t < .5 ? mix(vec3(.435, .78, .74), vec3(.85, .78, .41), t * 2.) : mix(vec3(.85, .78, .41), vec3(.76, .31, .18), t * 2. - 1.); }

void main() {
  vec4 t0 = tileData(0), st = tileData(4), c;
  vec2 pw = fwidth(vP); int flags = int(st.x); bool out_ = (flags & 4) != 0;
#if MODE > 0
  vec2 size = t0.zw, pad = min(vec2(8), floor(size / 8.)), inner = size - 2. * pad;
#endif
#if MODE == 2
  c = texture(uSkin, (pad + vP * inner) / size);
#else
  vec4 lm = tileData(1), uvA = tileData(2), uvB = tileData(3);
  vec2 uv = mix(mix(uvA.xy, uvA.zw, vP.x), mix(uvB.xy, uvB.zw, vP.x), vP.y);
  vec3 g = uSeamless > 0. ? vPos * uSeamless : vec3(uv, 0.), dx = dFdx(g), dy = dFdy(g);
#if MODE == 1
  if (max(pw.x * inner.x, pw.y * inner.y) <= 1.) {
    vec2 t = vP * inner - .5, i = floor(t), f = t - i;
    float span = uSeamless > 0. ? st.w * uSeamless : max(length(uvA.zw - uvA.xy) / inner.x, length(uvB.xy - uvA.xy) / inner.y);
    c = vec4(0);
    for (int k = 0; k < 4; k++) {
      vec2 o = vec2(k & 1, k >> 1), w = mix(1. - f, f, o);
      c += w.x * w.y * shade(clamp((i + o + .5) / inner, 0., 1.), t0, lm, uvA, uvB, dx, dy, span);
    }
  } else
#endif
  c = shade(vP, t0, lm, uvA, uvB, dx, dy, -1.);
#endif
  if (c.a < .5) discard;
#if MODE > 0
  if (out_) {
    ivec2 s = ivec2(gl_FragCoord.xy) / 3; if (((s.x + s.y) & 1) == 0) discard;
    c.rgb = mix(vec3(dot(c.rgb, vec3(.3, .59, .11))), vec3(.3, .35, .27), .6);
  } else if (uPaint > 0) {
    float l = .4 + .9 * dot(c.rgb, vec3(.3, .59, .11));
    c.rgb = (uPaint == 1 ? ramp(clamp(log2(st.z) / 5., 0., 1.)) : tileData(5).rgb) * l;
  }
#endif
  if (uWire > 0.) {
    vec2 q = vP * t0.y, w = fwidth(q), f = fract(q), e = min(f, 1. - f) / w;
    bool even = ((int(floor(q.x)) + int(floor(q.y))) & 1) == 0;
    float d = abs(even ? f.x + f.y - 1. : f.x - f.y) / (even ? fwidth(q.x + q.y) : fwidth(q.x - q.y));
    float line = 1. - smoothstep(.4, 1.3, min(d, min(e.x, e.y)));
    c.rgb = mix(c.rgb, vec3(.89, .91, .86), line * .55 * clamp(1.5 - 4. * max(w.x, w.y), 0., 1.));
  }
  vec2 e = min(vP, 1. - vP) / pw; float edge = min(e.x, e.y);
  if ((flags & 1) != 0) c.rgb = edge < 2.6 ? vec3(.95, .84, .33) : mix(c.rgb, vec3(.95, .84, .33), .1);
  else if ((flags & 2) != 0) c.rgb = edge < 1.6 ? vec3(.89, .91, .86) : c.rgb * 1.08;
  oColor = vec4(c.rgb, 1.);
}`;

const WORLD_VS = `${HEAD}
layout(location=0) in vec3 aPos; layout(location=1) in vec4 aColor; uniform mat4 uVP; out vec3 vC;
void main() { vC = aColor.rgb; gl_Position = uVP * vec4(aPos, 1.); }`;
const WORLD_FS = `${HEAD}
in vec3 vC; out vec4 o; void main() { o = vec4(mix(vC, vec3(dot(vC, vec3(.3, .59, .11))), .35) * .92 + .015, 1.); }`;
const PICK_FS = `${HEAD}
in vec3 vPos; in vec2 vP; flat in int vTile; out vec4 o;
void main() { int i = vTile + 1; o = vec4(float(i & 255), float(i >> 8), 0., 255.) / 255.; }`;
const ZERO_FS = `${HEAD}
in vec3 vC; out vec4 o; void main() { o = vec4(0, 0, 0, 1); }`;

const sub = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
const add = (a, b, k = 1) => [a[0] + b[0] * k, a[1] + b[1] * k, a[2] + b[2] * k];
const len = a => Math.hypot(...a);
const norm = a => { const l = len(a) || 1; return a.map(v => v / l); };
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];

export class View {
  constructor(canvas) {
    this.canvas = canvas;
    const gl = this.gl = canvas.getContext("webgl2", { antialias: true, powerPreference: "high-performance" });
    if (!gl) throw new Error("This PC's browser engine has no WebGL 2, which the 3D view needs.");
    gl.getExtension("EXT_color_buffer_float"); this.aniso = gl.getExtension("EXT_texture_filter_anisotropic");
    this.tileProgs = [0, 1, 2].map(m => this.program(TILE_VS, tileShader(m))); this.worldProg = this.program(WORLD_VS, WORLD_FS);
    this.pickProg = this.program(TILE_VS, PICK_FS); this.zeroProg = this.program(WORLD_VS, ZERO_FS);
    this.eye = [0, 0, 0]; this.yaw = 0; this.pitch = 0; this.fov = 75;
    this.mode = "compare"; this.split = .5; this.paint = "textures"; this.wire = false; this.showWorld = true; this.light = 1;
    this.keep = []; this.map = null; this.dirty = true; this.white = this.texture(new Uint8Array([255, 255, 255, 255]), 1, 1, gl.RGBA8);
    this.fbo = null;
    new ResizeObserver(() => this.dirty = true).observe(canvas);
  }
  program(vs, fs) {
    const gl = this.gl, p = gl.createProgram(), parts = [];
    for (const [type, src] of [[gl.VERTEX_SHADER, vs], [gl.FRAGMENT_SHADER, fs]]) {
      const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s); gl.attachShader(p, s); parts.push(s);
    }
    gl.linkProgram(p); return { p, parts };
  }
  // The driver compiles in the background; asking for the result is what would wait for it.
  async ready() {
    const gl = this.gl, all = [...this.tileProgs, this.worldProg, this.pickProg, this.zeroProg], ext = gl.getExtension("KHR_parallel_shader_compile");
    while (ext && all.some(q => !gl.getProgramParameter(q.p, ext.COMPLETION_STATUS_KHR))) await new Promise(r => setTimeout(r, 20));
    for (const q of all) if (!q.u) this.link(q);
  }
  link(q) {
    const gl = this.gl, p = q.p, u = {};
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error("Shader: " + (q.parts.map(s => gl.getShaderInfoLog(s)).join("") || gl.getProgramInfoLog(p)));
    for (let i = 0; i < gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS); i++) {
      const name = gl.getActiveUniform(p, i).name; u[name.replace("[0]", "")] = gl.getUniformLocation(p, name);
    }
    q.u = u;
  }
  texture(data, w, h, format, opts = {}) {
    const gl = this.gl, t = gl.createTexture(), f = { [gl.RGBA32F]: gl.FLOAT, [gl.RGBA16F]: gl.HALF_FLOAT }[format] || gl.UNSIGNED_BYTE;
    gl.bindTexture(gl.TEXTURE_2D, t); gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
    gl.texImage2D(gl.TEXTURE_2D, 0, format, w, h, 0, gl.RGBA, f, data);
    const min = opts.mips ? gl.LINEAR_MIPMAP_LINEAR : opts.linear ? gl.LINEAR : gl.NEAREST;
    if (opts.mips) gl.generateMipmap(gl.TEXTURE_2D);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, min);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, opts.mips || opts.linear ? gl.LINEAR : gl.NEAREST);
    const wrap = opts.mips && !opts.clamp ? gl.REPEAT : gl.CLAMP_TO_EDGE;
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, wrap); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, wrap);
    if (opts.mips && this.aniso) gl.texParameterf(gl.TEXTURE_2D, this.aniso.TEXTURE_MAX_ANISOTROPY_EXT, 8);
    return t;
  }
  buffer(target, data) { const gl = this.gl, b = gl.createBuffer(); gl.bindBuffer(target, b); gl.bufferData(target, data, gl.STATIC_DRAW); return b; }

  unload() {
    const gl = this.gl; if (!this.map) return;
    this.map.textures.forEach(t => gl.deleteTexture(t)); this.map.buffers.forEach(b => gl.deleteBuffer(b));
    this.map.vaos.forEach(v => gl.deleteVertexArray(v)); this.map.skins.forEach(s => s && gl.deleteTexture(s.tex)); this.map = null; this.dirty = true;
  }
  load(head, arrays) {
    this.unload();
    const gl = this.gl, n = head.tiles.length, verts = arrays.verts, count = verts.length / 4;
    const grid = new Float32Array(count * 3);
    head.tiles.forEach((t, i) => { for (let y = 0, k = t.start * 3; y <= t.n; y++) for (let x = 0; x <= t.n; x++) { grid[k++] = x / t.n; grid[k++] = y / t.n; grid[k++] = i; } });
    const rows = Math.ceil(count / VERT_W), padded = a => { const o = new Float32Array(VERT_W * rows * 4); o.set(a); return o; };
    const m = this.map = { head, data: new Float32Array(TILE_W * n * 4), skins: new Array(n).fill(null), materials: head.materials.map(() => null) };
    const vb = this.buffer(gl.ARRAY_BUFFER, verts), gb = this.buffer(gl.ARRAY_BUFFER, grid);
    m.tileVao = gl.createVertexArray(); gl.bindVertexArray(m.tileVao);
    gl.bindBuffer(gl.ARRAY_BUFFER, vb); gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 16, 0);
    gl.bindBuffer(gl.ARRAY_BUFFER, gb); gl.enableVertexAttribArray(1); gl.vertexAttribPointer(1, 3, gl.FLOAT, false, 0, 0);
    const ib = this.buffer(gl.ELEMENT_ARRAY_BUFFER, arrays.index);
    m.worldVao = gl.createVertexArray(); gl.bindVertexArray(m.worldVao);
    const wp = this.buffer(gl.ARRAY_BUFFER, arrays.worldPos); gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 0, 0);
    const wc = this.buffer(gl.ARRAY_BUFFER, arrays.worldColor); gl.enableVertexAttribArray(1); gl.vertexAttribPointer(1, 4, gl.UNSIGNED_BYTE, true, 0, 0);
    const wi = this.buffer(gl.ELEMENT_ARRAY_BUFFER, arrays.worldIndex); gl.bindVertexArray(null);
    m.worldCount = arrays.worldIndex.length; m.indexCount = arrays.index.length;
    m.verts = this.texture(padded(verts), VERT_W, rows, gl.RGBA32F); m.normals = this.texture(padded(arrays.normals), VERT_W, rows, gl.RGBA32F);
    m.lightmap = this.texture(arrays.lightmap, ...head.lightmapSize, gl.RGBA16F, { linear: true });
    m.tiles = this.texture(m.data, TILE_W, n, gl.RGBA32F);
    m.buffers = [vb, gb, ib, wp, wc, wi]; m.vaos = [m.tileVao, m.worldVao]; m.textures = [m.verts, m.normals, m.lightmap, m.tiles];
    m.bounds = head.tiles.map(t => ({ c: t.lo.map((v, k) => (v + t.hi[k]) / 2), r: len(sub(t.hi, t.lo)) / 2 }));
    head.tiles.forEach((t, i) => { const d = m.data, o = i * TILE_W * 4; d[o] = t.start; d[o + 1] = t.n; d.set(t.lm, o + 4); d.set(t.uv, o + 8); });
    // consecutive displacements with the same material draw together
    m.runs = []; const order = head.tiles.map((_, i) => i).sort((a, b) => head.tiles[a].first - head.tiles[b].first);
    for (const i of order) { const t = head.tiles[i], r = m.runs.at(-1); if (r && r.mat === t.mat) { r.count += t.count; r.tiles.push(i); } else m.runs.push({ mat: t.mat, first: t.first, count: t.count, tiles: [i] }); }
    this.dirty = true;
  }
  // per displacement: skin size, units per pixel, flags (1 selected, 2 hovered, 4 left out), model colour
  setTile(i, { w, h, upp, flags, color }) {
    const d = this.map.data, o = i * TILE_W * 4; d[o + 2] = w; d[o + 3] = h; d[o + 16] = flags; d[o + 18] = upp; d[o + 19] = upp; d.set(color, o + 20);
  }
  commitTiles() {
    const gl = this.gl, m = this.map; gl.bindTexture(gl.TEXTURE_2D, m.tiles);
    gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, 0, TILE_W, m.head.tiles.length, gl.RGBA, gl.FLOAT, m.data); this.dirty = true;
  }
  layerTexture(px, w, h, srgb) { const t = this.texture(px, w, h, srgb ? this.gl.SRGB8_ALPHA8 : this.gl.RGBA8, { mips: true }); this.map.textures.push(t); return t; }
  setMaterial(i, info, tex) { this.map.materials[i] = { info, tex }; this.dirty = true; }
  setSkin(i, key, px, w, h, raw) {
    this.dropSkin(i); const tex = this.texture(px, w, h, this.gl.RGBA8, { mips: true, clamp: true });
    this.map.skins[i] = { key, raw, w, h, tex, bytes: w * h * 5.4, used: performance.now() }; this.dirty = true;
  }
  dropSkin(i) { const s = this.map.skins[i]; if (s) { this.gl.deleteTexture(s.tex); this.map.skins[i] = null; this.dirty = true; } }

  // ------------------------------------------------------------ camera (Source axes: x forward, y left, z up)
  basis() {
    const y = this.yaw * Math.PI / 180, p = this.pitch * Math.PI / 180;
    const f = [Math.cos(p) * Math.cos(y), Math.cos(p) * Math.sin(y), -Math.sin(p)], r = [Math.sin(y), -Math.cos(y), 0];
    return { f, r, u: cross(r, f) };
  }
  matrix(shape) {
    const { f, r, u } = this.basis(), e = this.eye, n = 6, far = 131072, a = shape || this.canvas.width / this.canvas.height;
    const kx = 1 / (Math.tan(this.fov * Math.PI / 360) * Math.max(a, .5) * .75), ky = kx * a;
    const z = -(far + n) / (far - n), w = -2 * far * n / (far - n), t = [-dot(r, e), -dot(u, e), dot(f, e)];
    return new Float32Array([r[0] * kx, u[0] * ky, -f[0] * z, f[0], r[1] * kx, u[1] * ky, -f[1] * z, f[1], r[2] * kx, u[2] * ky, -f[2] * z, f[2],
      t[0] * kx, t[1] * ky, t[2] * z + w, -t[2]]);
  }
  // displacements on screen, largest first
  visible() {
    const m = this.map, v = this.matrix(), out = [];
    for (let i = 0; i < m.bounds.length; i++) {
      const { c, r } = m.bounds[i], x = v[0] * c[0] + v[4] * c[1] + v[8] * c[2] + v[12], y = v[1] * c[0] + v[5] * c[1] + v[9] * c[2] + v[13], w = v[3] * c[0] + v[7] * c[1] + v[11] * c[2] + v[15];
      if (w < -r || Math.abs(x) > w + r * 2.6 || Math.abs(y) > w + r * 2.6) continue;
      out.push([r / Math.max(w, 1), i]);
    }
    return out.sort((a, b) => b[0] - a[0]).map(e => e[1]);
  }

  // ------------------------------------------------------------ drawing
  resize() {
    const c = this.canvas, s = Math.min(devicePixelRatio || 1, 2), w = Math.max(1, Math.round(c.clientWidth * s)), h = Math.max(1, Math.round(c.clientHeight * s));
    if (c.width !== w || c.height !== h) { c.width = w; c.height = h; this.dirty = true; }
  }
  draw() {
    this.resize(); if (!this.dirty) return false;
    this.dirty = false;
    const gl = this.gl, c = this.canvas; gl.bindFramebuffer(gl.FRAMEBUFFER, null); gl.disable(gl.SCISSOR_TEST);
    gl.viewport(0, 0, c.width, c.height); gl.clearColor(.137, .157, .118, 1); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    if (!this.map) return true;
    gl.enable(gl.DEPTH_TEST); gl.enable(gl.CULL_FACE); const vp = this.matrix();
    if (this.showWorld) this.world(this.worldProg, vp);
    const x = this.mode === "compare" ? Math.round(this.split * c.width) : this.mode === "source" ? c.width : 0;
    gl.enable(gl.SCISSOR_TEST);
    if (x > 0) { gl.scissor(0, 0, x, c.height); this.terrain(vp, false); }
    if (x < c.width) { gl.scissor(x, 0, c.width - x, c.height); this.terrain(vp, true); }
    gl.disable(gl.SCISSOR_TEST);
    return true;
  }
  world(prog, vp) {
    const gl = this.gl; if (!this.map.worldCount) return;
    gl.useProgram(prog.p); gl.uniformMatrix4fv(prog.u.uVP, false, vp); gl.bindVertexArray(this.map.worldVao);
    gl.drawElements(gl.TRIANGLES, this.map.worldCount, gl.UNSIGNED_INT, 0);
  }
  terrain(vp, gold) {
    const gl = this.gl, m = this.map, h = m.head, seen = new Set(this.visible()), now = performance.now(); let prog = null;
    gl.bindVertexArray(m.tileVao);
    const bind = (unit, name, tex) => { gl.activeTexture(gl.TEXTURE0 + unit); gl.bindTexture(gl.TEXTURE_2D, tex || this.white); gl.uniform1i(prog.u[name], unit); };
    const use = k => {
      prog = this.tileProgs[k]; const { p, u } = prog; gl.useProgram(p); gl.uniformMatrix4fv(u.uVP, false, vp);
      bind(0, "uVerts", m.verts); bind(1, "uNormals", m.normals); bind(2, "uLight", m.lightmap); bind(3, "uTiles", m.tiles);
      gl.uniform2f(u.uLightSize, ...h.lightmapSize); gl.uniform1f(u.uLightScale, h.exposure * (gold ? this.light : 1));
      gl.uniform1f(u.uWire, this.wire ? 1 : 0); gl.uniform1i(u.uPaint, { textures: 0, sharpness: 1, models: 2 }[this.paint]);
    };
    // neighbours in the index buffer go out as one draw call
    const draw = tiles => {
      for (let k = 0; k < tiles.length;) {
        const first = h.tiles[tiles[k]].first; let end = first;
        while (k < tiles.length && h.tiles[tiles[k]].first === end) end += h.tiles[tiles[k++]].count;
        gl.drawElements(gl.TRIANGLES, end - first, gl.UNSIGNED_INT, first * 4);
      }
    };
    const skin = k => gold && m.skins[k] && !m.skins[k].stale ? m.skins[k] : null;
    if (gold) {
      use(2); bind(4, "uSkin", null);
      for (const k of seen) { const s = skin(k); if (s) { s.used = now; gl.bindTexture(gl.TEXTURE_2D, s.tex); draw([k]); } }
    }
    use(gold ? 1 : 0); const u = prog.u;
    for (const run of m.runs) {
      const tiles = run.tiles.filter(k => seen.has(k) && !skin(k)), mat = (!gold && m.originals?.[run.mat]) || m.materials[run.mat]; if (!mat || !tiles.length) continue;
      const { info: i, tex: t } = mat;
      bind(4, "uBase", t.base); bind(5, "uBase2", t.base2); bind(6, "uMod", t.modulate); bind(7, "uDetail", t.detail);
      gl.uniform1i(u.uHas2, t.base2 ? 1 : 0); gl.uniform1i(u.uHasMod, t.modulate ? 1 : 0); gl.uniform1i(u.uDetailMode, t.detail ? i.detailMode : -1);
      gl.uniform1i(u.uUnlit, i.unlit ? 1 : 0); gl.uniform1i(u.uMasked, i.masked ? 1 : 0); gl.uniform1f(u.uSeamless, i.seamless); gl.uniform1f(u.uDetailStrength, i.detailStrength);
      gl.uniform2f(u.uDetailScale, ...i.detailScale); gl.uniform3f(u.uTint, ...i.tint); gl.uniform3fv(u.uXf, i.transform); gl.uniform3fv(u.uModXf, i.modTransform);
      draw(tiles);
    }
    gl.bindVertexArray(null);
  }
  // which displacements a camera would see: { tile: share of the picture }, from a tiny off-screen picture
  survey(eye, yaw, pitch) {
    const gl = this.gl, W = 96, H = 64, keep = [this.eye, this.yaw, this.pitch], seen = new Map();
    if (!this.small) {
      const f = gl.createFramebuffer(), rb = fmt => { const r = gl.createRenderbuffer(); gl.bindRenderbuffer(gl.RENDERBUFFER, r); gl.renderbufferStorage(gl.RENDERBUFFER, fmt, W, H); return r; };
      const a = rb(gl.RGBA8), b = rb(gl.DEPTH_COMPONENT24); gl.bindFramebuffer(gl.FRAMEBUFFER, f);
      gl.framebufferRenderbuffer(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.RENDERBUFFER, a); gl.framebufferRenderbuffer(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.RENDERBUFFER, b);
      this.small = { f, px: new Uint8Array(W * H * 4) };
    }
    Object.assign(this, { eye, yaw, pitch }); const vp = this.matrix(W / H); [this.eye, this.yaw, this.pitch] = keep;
    gl.bindFramebuffer(gl.FRAMEBUFFER, this.small.f); gl.viewport(0, 0, W, H); gl.disable(gl.SCISSOR_TEST); this.ids(vp);
    gl.readPixels(0, 0, W, H, gl.RGBA, gl.UNSIGNED_BYTE, this.small.px); gl.bindFramebuffer(gl.FRAMEBUFFER, null); this.dirty = true;
    const p = this.small.px; for (let k = 0; k < p.length; k += 4) { const i = p[k] + p[k + 1] * 256 - 1; if (i >= 0) seen.set(i, (seen.get(i) || 0) + 1 / (W * H)); }
    return seen;
  }
  ids(vp) {
    const gl = this.gl; gl.clearColor(0, 0, 0, 1); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT); gl.enable(gl.DEPTH_TEST); gl.enable(gl.CULL_FACE);
    if (this.showWorld) this.world(this.zeroProg, vp);
    gl.useProgram(this.pickProg.p); gl.uniformMatrix4fv(this.pickProg.u.uVP, false, vp); gl.bindVertexArray(this.map.tileVao);
    gl.drawElements(gl.TRIANGLES, this.map.indexCount, gl.UNSIGNED_INT, 0); gl.bindVertexArray(null);
  }
  // displacement under a point in CSS pixels, or -1
  pick(x, y) {
    const gl = this.gl, c = this.canvas; if (!this.map) return -1;
    if (!this.fbo || this.fbo.w !== c.width || this.fbo.h !== c.height) {
      if (this.fbo) { gl.deleteFramebuffer(this.fbo.f); gl.deleteRenderbuffer(this.fbo.a); gl.deleteRenderbuffer(this.fbo.b); }
      const f = gl.createFramebuffer(), rb = fmt => { const r = gl.createRenderbuffer(); gl.bindRenderbuffer(gl.RENDERBUFFER, r); gl.renderbufferStorage(gl.RENDERBUFFER, fmt, c.width, c.height); return r; };
      const a = rb(gl.RGBA8), b = rb(gl.DEPTH_COMPONENT24); gl.bindFramebuffer(gl.FRAMEBUFFER, f);
      gl.framebufferRenderbuffer(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.RENDERBUFFER, a); gl.framebufferRenderbuffer(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.RENDERBUFFER, b);
      this.fbo = { f, a, b, w: c.width, h: c.height };
    }
    const s = c.width / c.clientWidth, px = Math.floor(x * s), py = c.height - 1 - Math.floor(y * s), vp = this.matrix(), out = new Uint8Array(4);
    gl.bindFramebuffer(gl.FRAMEBUFFER, this.fbo.f); gl.viewport(0, 0, c.width, c.height); gl.enable(gl.SCISSOR_TEST); gl.scissor(px, py, 1, 1);
    this.ids(vp); gl.readPixels(px, py, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, out); gl.disable(gl.SCISSOR_TEST); gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    return out[0] + out[1] * 256 - 1;
  }
}
export { add, sub, len, norm, cross, dot };
