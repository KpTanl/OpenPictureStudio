/* 工作台演示：在浏览器里用 WebGL 2 跑 OPS 调色的同一套公式（native/ops_accel 的 color.wgsl 与 src/application/gpu_color.py）。
   原片由 OPS 导出：观感「原彩」、曝光 −1 EV，线性值到 2.0 都留在 8 位文件里，这里先乘回 2。之后依次是
   白平衡 → 曝光 → 转到显示 sRGB → OPS 观感两层 → 阴影高光（引导滤波得到的底层）与黑白色阶 → 对比度
   → 色彩混合、鲜艳度、饱和度 → 色域收拢。纹理、清晰度、去朦胧、曲线和局部蒙版不在演示里。 */
(() => {
  "use strict";
  const root = document.querySelector(".studio");
  if (!root) return;

  // ---- OPS 的常数：观感两层（src/core/looks.py 的 RAW_BASE、OPS_STYLE）与色彩混合的八色 ----
  const RAW_BASE_TONE = [0, .028776, .058681, .099109, .149874, .214056, .287524, .350161, .406273, .468511, .529423,
    .581885, .627987, .675842, .725933, .770519, .810645, .84491, .868395, .884974, .899075, .912308, .925132, .935985,
    .944123, .951108, .958092, .965077, .972062, .979046, .986031, .993015, 1];
  const RAW_BASE_SAT = [1.418728, 1.273823, 1.320443, 1.467065, 1.441712, 1.263508, 1.194026, 1.180358, 1.064055,
    1.026049, 1.270783, 1.498943];
  const STYLE_TONE = [0, .038905, .074576, .106927, .13637, .163811, .19054, .216696, .241683, .266605, .293424, .32312,
    .355184, .387078, .417583, .447846, .478391, .509556, .542654, .577985, .613684, .646648, .675919, .704031, .732775,
    .76226, .792462, .823401, .857654, .896875, .935382, .968825, 1];
  const STYLE_SAT = [.894406, .893831, .874973, .847233, .83609, .855437, .876442, .869928, .851659, .85223, .868625,
    .883536];
  const MIXER = { red: [0, 35], orange: [30, 30], yellow: [60, 35], green: [120, 50], cyan: [180, 45], blue: [240, 45],
    purple: [275, 35], magenta: [305, 45] };
  const KEYS = ["temperature", "tint", "exposure_amt", "contrast_amt", "highlights", "shadows", "whites", "blacks",
    "vibrance_amt", "saturation_amt"];
  const zero = Object.fromEntries(KEYS.map((key) => [key, 0]));
  const ORIGINAL = { look: "none", ...zero, color_mixer: null };
  const OPENED = { ...ORIGINAL, look: "ops_v2" };
  // 作者给这张荷花调色时用的那一组参数
  const AUTHOR = { ...OPENED, exposure_amt: 5, temperature: 2, tint: 3, contrast_amt: 14, highlights: -28, shadows: 18,
    blacks: -8, vibrance_amt: 4,
    color_mixer: { green: { sat: -18, lum: -6 }, yellow: { sat: -12 }, magenta: { sat: 6 }, red: { sat: 4 } } };

  const VERTEX = `#version 300 es
void main() { vec2 p = vec2(float((gl_VertexID << 1) & 2), float(gl_VertexID & 2)); gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0); }`;

  const FRAGMENT = `#version 300 es
precision highp float;
precision highp int;
uniform sampler2D uSrc;
uniform highp sampler2D uAB;
uniform sampler2D uLuma;
uniform int uPass;
uniform ivec2 uSize;
uniform ivec2 uFull;
uniform ivec2 uLow;
uniform vec3 uInit;
uniform int uLook;
uniform float uTone[66];
uniform float uHueSat[24];
uniform vec4 uZones;
uniform int uBase;
uniform vec3 uColor;
uniform int uMixCount;
uniform vec4 uMixA[8];
uniform float uMixL[8];
out vec4 outColor;

float lum(vec3 v) { return dot(v, vec3(0.2126, 0.7152, 0.0722)); }
vec3 decode(vec3 v) { return mix(pow(max((v + 0.055) / 1.055, vec3(0.0)), vec3(2.4)), v / 12.92, lessThanEqual(v, vec3(0.04045))); }
vec3 encode(vec3 v) {
  return clamp(mix(1.055 * pow(max(v, vec3(0.0)), vec3(1.0 / 2.4)) - 0.055, v * 12.92, lessThanEqual(v, vec3(0.0031308))), 0.0, 1.0);
}
vec3 balance(vec3 v, float t, float tint) {
  vec3 g = exp2(vec3(t * 1.35, -tint * 0.8, -t * 1.35) / 100.0);
  return v * (g / max(lum(g), 0.0001));
}
float shoulder(float v, float scale) {
  float y = v * scale;
  if (y <= 0.75) return y;
  float white = sqrt(scale);
  float k = (white - 1.0) / (0.25 * (white - 0.75));
  return min(0.75 + (y - 0.75) / (1.0 + (y - 0.75) * k), 1.0);
}
vec3 expose(vec3 v, float ev) {
  if (ev == 0.0) return v;
  float scale = exp2(clamp(ev, -10.0, 10.0));
  if (scale <= 1.0) return v * scale;
  vec3 c = clamp(v, 0.0, 1.0);
  float hi = max(max(c.r, c.g), c.b), lo = min(min(c.r, c.g), c.b);
  vec3 ratio = hi > lo ? (c - lo) / (hi - lo) : vec3(0.0);
  float a = shoulder(lo, scale);
  return a + (shoulder(hi, scale) - a) * ratio;
}
vec3 hsl(vec3 v, float eps) {
  float hi = max(max(v.r, v.g), v.b), lo = min(min(v.r, v.g), v.b), d = hi - lo, l = (hi + lo) * 0.5;
  if (d < eps) return vec3(0.0, 0.0, l);
  float h = 60.0 * ((v.r - v.g) / d + 4.0);
  if (abs(hi - v.r) < eps) h = 60.0 * ((v.g - v.b) / d);
  else if (abs(hi - v.g) < eps) h = 60.0 * ((v.b - v.r) / d + 2.0);
  h -= floor(h / 360.0) * 360.0;
  float den = 1.0 - abs(2.0 * l - 1.0), s = 0.0;
  if (den >= eps) s = clamp(d / den, 0.0, 1.0);
  return vec3(h, s, l);
}
vec3 rgb(vec3 c) {
  float ch = (1.0 - abs(2.0 * c.z - 1.0)) * c.y, h = c.x / 60.0;
  float x = ch * (1.0 - abs((h - 2.0 * floor(h / 2.0)) - 1.0));
  int k = int(floor(h)) % 6;
  vec3 v = k == 0 ? vec3(ch, x, 0.0) : k == 1 ? vec3(x, ch, 0.0) : k == 2 ? vec3(0.0, ch, x)
         : k == 3 ? vec3(0.0, x, ch) : k == 4 ? vec3(x, 0.0, ch) : vec3(ch, 0.0, x);
  return clamp(v + (c.z - ch * 0.5), 0.0, 1.0);
}
vec3 mixColors(vec3 v) {
  vec3 c = hsl(v, 0.0000001);
  float h = c.x, s = c.y, l = c.z;
  if (uMixCount == 0 || s < 0.000001) return v;
  float t = clamp((s - 0.02) / 0.06, 0.0, 1.0), soft = t * t * (3.0 - 2.0 * t);
  float w[8];
  float total = 0.0;
  for (int i = 0; i < 8; i++) {
    w[i] = 0.0;
    if (i >= uMixCount) continue;
    float delta = h - uMixA[i].x + 180.0;
    float d = abs(delta - floor(delta / 360.0) * 360.0 - 180.0);
    if (d < uMixA[i].y) { float cs = cos(1.5707963267948966 * (d / uMixA[i].y)); w[i] = cs * cs * soft; }
    total += w[i];
  }
  if (total <= 0.000001) return v;
  vec3 change = vec3(0.0);
  for (int i = 0; i < 8; i++) {
    if (i >= uMixCount) break;
    float wi = w[i] / max(total, 1.0);
    if (wi <= 0.0000001) continue;
    float sat = uMixA[i].w, light = uMixL[i];
    change += wi * vec3(uMixA[i].z / 100.0 * 45.0, sat / 100.0 * (sat > 0.0 ? 1.0 - s : s), light / 100.0 * (light > 0.0 ? 1.0 - l : l));
  }
  float nh = h + change.x;
  return rgb(vec3(nh - floor(nh / 360.0) * 360.0, clamp(s + change.y, 0.0, 1.0), clamp(l + change.z, 0.0, 1.0)));
}
float toneLut(float v, int k) {
  float x = clamp(v, 0.0, 1.0) * 32.0;
  int i = int(x);
  float t = x - float(i);
  return uTone[k * 33 + i] * (1.0 - t) + uTone[k * 33 + min(i + 1, 32)] * t;
}
vec3 lookStage(vec3 v, int k) {
  float l = lum(v);
  v = clamp(v * (toneLut(l, k) / max(l, 0.0001)), 0.0, 1.0);
  float h0 = hsl(v, 0.000000000001).x - 15.0;
  if (h0 < 0.0) h0 += 360.0;
  float x = h0 / 30.0;
  int a = min(int(x), 11);
  float t = x - float(a);
  float gain = uHueSat[k * 12 + a] * (1.0 - t) + uHueSat[k * 12 + (a + 1) % 12] * t;
  float m = lum(v);
  return clamp(m + gain * (v - m), 0.0, 1.0);
}
float zone(float v, float lo, float hi, float amount, bool point, bool bright) {
  if (amount == 0.0 || v < lo || v > hi) return 0.0;
  float u = clamp((v - lo) / (hi - lo), 0.0, 1.0), d = bright ? 1.0 - u : u;
  float w = clamp(point ? 1.0 - d : sin(3.141592653589793 * d), 0.0, 1.0);
  return amount / 100.0 * (w * w * (3.0 - 2.0 * w)) * (45.0 / 255.0);
}
vec3 equalGain(vec3 v, float l, float desired) {
  float gain = desired / max(l, 0.001 / 255.0), blend = clamp(l / (16.0 / 255.0), 0.0, 1.0);
  return blend * (v * gain) + (1.0 - blend) * (v + (desired - l));
}
vec3 gamut(vec3 v) {
  float l = lum(v);
  vec3 c = v - l;
  float scale = 1.0;
  for (int n = 0; n < 3; n++) {
    if (c[n] > 0.00000001) scale = min(scale, (1.0 - l) / c[n]);
    else if (c[n] < -0.00000001) scale = min(scale, -l / c[n]);
  }
  return l + c * clamp(scale, 0.0, 1.0);
}
vec4 pack(float l) {
  float q = floor(clamp(l, 0.0, 1.0) * 65535.0 + 0.5), hi = floor(q / 256.0);
  return vec4(hi / 255.0, (q - hi * 256.0) / 255.0, 0.0, 1.0);
}
float unpack(vec4 c) { vec2 b = floor(c.rg * 255.0 + 0.5); return (b.x * 256.0 + b.y) / 65535.0; }
// 帧缓冲的第 r 行是图像的倒数第 r 行
float lumaAt(ivec2 q) { return unpack(texelFetch(uLuma, ivec2(q.x, uFull.y - 1 - q.y), 0)); }
vec3 toneInput(ivec2 p) {
  vec3 v = decode(texelFetch(uSrc, p, 0).rgb) * 2.0;
  v = encode(expose(balance(v, uInit.x, uInit.y), uInit.z));
  if (uLook == 1) { v = lookStage(v, 0); v = lookStage(v, 1); }
  return v;
}
// 引导滤波的底层：低分辨率系数双线性放大到这一点，q = a·I + b
float baseAt(ivec2 p, float luma) {
  vec2 pos = clamp((vec2(p) + 0.5) * vec2(uLow) / vec2(uFull) - 0.5, vec2(0.0), vec2(uLow) - 1.0);
  ivec2 a = ivec2(floor(pos)), b = min(a + 1, uLow - 1);
  vec2 t = fract(pos);
  vec2 ab = mix(mix(texelFetch(uAB, a, 0).rg, texelFetch(uAB, ivec2(b.x, a.y), 0).rg, t.x),
                mix(texelFetch(uAB, ivec2(a.x, b.y), 0).rg, texelFetch(uAB, b, 0).rg, t.x), t.y);
  return ab.x * luma + ab.y;
}
void main() {
  ivec2 f = ivec2(gl_FragCoord.xy);
  ivec2 p = ivec2(f.x, uSize.y - 1 - f.y);
  if (uPass == 2) {
    vec2 pos = clamp((vec2(p) + 0.5) * vec2(uFull) / vec2(uLow) - 0.5, vec2(0.0), vec2(uFull) - 1.0);
    ivec2 a = ivec2(floor(pos)), b = min(a + 1, uFull - 1);
    vec2 t = fract(pos);
    outColor = pack(mix(mix(lumaAt(a), lumaAt(ivec2(b.x, a.y)), t.x), mix(lumaAt(ivec2(a.x, b.y)), lumaAt(b), t.x), t.y));
    return;
  }
  vec3 v = toneInput(p);
  float original = lum(v);
  if (uPass == 1) { outColor = pack(original); return; }
  if (uZones != vec4(0.0)) {
    float current = original;
    if (uBase == 1) {
      float b = baseAt(p, original);
      current = b + zone(b, 0.0, 128.0 / 255.0, uZones.x, false, false);
      current += zone(b, 128.0 / 255.0, 1.0, uZones.y, false, true);
      current += original - b;
    }
    float desired = current + zone(current, 0.0, 80.0 / 255.0, uZones.z, true, false);
    desired += zone(current, 175.0 / 255.0, 1.0, uZones.w, true, true);
    v = equalGain(v, original, clamp(desired, 0.0, 1.0));
  }
  if (abs(uColor.x - 1.0) >= 0.0001) {
    vec3 c = clamp(v, 0.0, 1.0);
    float a = max(uColor.x, 0.001);
    vec3 d = pow(c, vec3(a));
    v = d / (d + pow(1.0 - c, vec3(a)) + 0.000000000001);
  }
  v = mixColors(v);
  float amount = uColor.y / 100.0;
  float s = clamp(max(max(v.r, v.g), v.b) - min(min(v.r, v.g), v.b), 0.0, 1.0);
  float t = clamp((s - 0.03) / 0.09, 0.0, 1.0);
  float gain = amount > 0.0 ? 1.0 + amount * 0.6 * (t * t * (3.0 - 2.0 * t)) * (1.0 - s) : 1.0 + amount * 0.75;
  float m = lum(v);
  v = m + (v - m) * gain;
  m = lum(v);
  v = m + (v - m) * uColor.z;
  outColor = vec4(clamp(gamut(v), 0.0, 1.0), 1.0);
}`;

  // ---- 引导滤波的系数（与 OPS 的快速引导滤波相同：先双线性缩小，再在低分辨率上求 a、b） ----
  const boxMean = (src, w, h, r) => {
    const tmp = new Float64Array(w * h), out = new Float32Array(w * h);
    for (let y = 0; y < h; y++) {
      const row = y * w;
      let sum = 0;
      for (let i = 0; i <= Math.min(r, w - 1); i++) sum += src[row + i];
      for (let x = 0; x < w; x++) {
        tmp[row + x] = sum / (Math.min(x + r, w - 1) - Math.max(x - r, 0) + 1);
        if (x + r + 1 < w) sum += src[row + x + r + 1];
        if (x - r >= 0) sum -= src[row + x - r];
      }
    }
    for (let x = 0; x < w; x++) {
      let sum = 0;
      for (let i = 0; i <= Math.min(r, h - 1); i++) sum += tmp[i * w + x];
      for (let y = 0; y < h; y++) {
        out[y * w + x] = sum / (Math.min(y + r, h - 1) - Math.max(y - r, 0) + 1);
        if (y + r + 1 < h) sum += tmp[(y + r + 1) * w + x];
        if (y - r >= 0) sum -= tmp[(y - r) * w + x];
      }
    }
    return out;
  };
  const guided = (luma, w, h, r, eps) => {
    const n = w * h, square = new Float32Array(n), a = new Float32Array(n), b = new Float32Array(n);
    for (let i = 0; i < n; i++) square[i] = luma[i] * luma[i];
    const mean = boxMean(luma, w, h, r), meanSquare = boxMean(square, w, h, r);
    for (let i = 0; i < n; i++) {
      const variance = meanSquare[i] - mean[i] * mean[i];
      a[i] = variance / (variance + eps);
      b[i] = mean[i] - a[i] * mean[i];
    }
    const meanA = boxMean(a, w, h, r), meanB = boxMean(b, w, h, r), ab = new Float32Array(n * 2);
    for (let i = 0; i < n; i++) { ab[2 * i] = meanA[i]; ab[2 * i + 1] = meanB[i]; }
    return ab;
  };

  // ---- 渲染器 ----
  const createRenderer = (canvas, image) => {
    const gl = canvas.getContext("webgl2", { antialias: false, depth: false, stencil: false, premultipliedAlpha: false });
    if (!gl) throw new Error("webgl2");
    const W = image.naturalWidth, H = image.naturalHeight;
    canvas.width = W;
    canvas.height = H;
    const compile = (type, source) => {
      const shader = gl.createShader(type);
      gl.shaderSource(shader, source);
      gl.compileShader(shader);
      if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(shader));
      return shader;
    };
    const program = gl.createProgram();
    gl.attachShader(program, compile(gl.VERTEX_SHADER, VERTEX));
    gl.attachShader(program, compile(gl.FRAGMENT_SHADER, FRAGMENT));
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(program));
    gl.useProgram(program);
    gl.bindVertexArray(gl.createVertexArray());
    const u = {};
    for (const name of ["uSrc", "uAB", "uLuma", "uPass", "uSize", "uFull", "uLow", "uInit", "uLook", "uTone", "uHueSat",
      "uZones", "uBase", "uColor", "uMixCount", "uMixA", "uMixL"]) u[name] = gl.getUniformLocation(program, name);

    const texture = (unit, width, height, internal, format, type, data) => {
      const t = gl.createTexture();
      gl.activeTexture(gl.TEXTURE0 + unit);
      gl.bindTexture(gl.TEXTURE_2D, t);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      gl.texImage2D(gl.TEXTURE_2D, 0, internal, width, height, 0, format, type, data);
      return t;
    };
    gl.pixelStorei(gl.UNPACK_COLORSPACE_CONVERSION_WEBGL, gl.NONE);
    gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false);
    gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false);
    const source = gl.createTexture();
    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D, source);
    for (const [key, value] of [[gl.TEXTURE_MIN_FILTER, gl.NEAREST], [gl.TEXTURE_MAG_FILTER, gl.NEAREST],
      [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, key, value);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, gl.RGBA, gl.UNSIGNED_BYTE, image);

    // 阴影、高光的引导滤波（gpu_color.tone_filter）：半径、eps、降采样倍数按整幅短边取
    const side = Math.min(W, H);
    const radius = Math.max(4, Math.floor(side / 48));
    const subsample = Math.max(2, Math.min(6, Math.floor(side / 256)));
    const r = Math.max(1, Math.floor(radius / subsample));
    const eps = Math.fround(0.04 * 0.04);
    const lw = Math.max(1, Math.floor(W / subsample)), lh = Math.max(1, Math.floor(H / subsample));
    const target = (width, height) => {
      const t = texture(2, width, height, gl.RGBA8, gl.RGBA, gl.UNSIGNED_BYTE, null);
      const fb = gl.createFramebuffer();
      gl.bindFramebuffer(gl.FRAMEBUFFER, fb);
      gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, t, 0);
      gl.bindFramebuffer(gl.FRAMEBUFFER, null);
      return { t, fb };
    };
    const fullLuma = target(W, H), lowLuma = target(lw, lh);
    const ab = texture(1, lw, lh, gl.RG32F, gl.RG, gl.FLOAT, null);
    const lowPixels = new Uint8Array(lw * lh * 4), lowValues = new Float32Array(lw * lh);
    gl.activeTexture(gl.TEXTURE2);
    gl.bindTexture(gl.TEXTURE_2D, null);

    gl.uniform1i(u.uSrc, 0);
    gl.uniform1i(u.uAB, 1);
    gl.uniform1i(u.uLuma, 2);
    gl.uniform2i(u.uFull, W, H);
    gl.uniform2i(u.uLow, lw, lh);
    gl.uniform1fv(u.uTone, [...RAW_BASE_TONE, ...STYLE_TONE]);
    gl.uniform1fv(u.uHueSat, [...RAW_BASE_SAT, ...STYLE_SAT]);

    let baseKey = "";
    const pass = (n, fb, width, height) => {
      gl.bindFramebuffer(gl.FRAMEBUFFER, fb);
      gl.viewport(0, 0, width, height);
      gl.uniform1i(u.uPass, n);
      gl.uniform2i(u.uSize, width, height);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    };
    const updateBase = () => {
      pass(1, fullLuma.fb, W, H);
      gl.activeTexture(gl.TEXTURE2);
      gl.bindTexture(gl.TEXTURE_2D, fullLuma.t);
      pass(2, lowLuma.fb, lw, lh);
      gl.readPixels(0, 0, lw, lh, gl.RGBA, gl.UNSIGNED_BYTE, lowPixels);
      gl.bindTexture(gl.TEXTURE_2D, null);
      for (let row = 0; row < lh; row++) {
        const from = row * lw * 4, to = (lh - 1 - row) * lw;
        for (let x = 0; x < lw; x++) lowValues[to + x] = (lowPixels[from + 4 * x] * 256 + lowPixels[from + 4 * x + 1]) / 65535;
      }
      gl.activeTexture(gl.TEXTURE1);
      gl.bindTexture(gl.TEXTURE_2D, ab);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RG32F, lw, lh, 0, gl.RG, gl.FLOAT, guided(lowValues, lw, lh, r, eps));
    };

    // 界面取值换成引擎参数（src/core/tools/color.py 的 ui_to_engine）
    const draw = (ui) => {
      const ev = ui.exposure_amt / 100;
      gl.uniform3f(u.uInit, ui.temperature, ui.tint, ev);
      gl.uniform1i(u.uLook, ui.look === "ops_v2" ? 1 : 0);
      gl.uniform4f(u.uZones, ui.shadows, ui.highlights, ui.blacks, ui.whites);
      gl.uniform3f(u.uColor, 1 + ui.contrast_amt / 280, ui.vibrance_amt, 1 + ui.saturation_amt / 200);
      const mixer = ui.color_mixer || {};
      const channels = Object.keys(MIXER).filter((key) => mixer[key] && ["hue", "sat", "lum"].some((part) => mixer[key][part]));
      const a = new Float32Array(32), l = new Float32Array(8);
      channels.forEach((key, i) => {
        a.set([...MIXER[key], mixer[key].hue || 0, mixer[key].sat || 0], i * 4);
        l[i] = mixer[key].lum || 0;
      });
      gl.uniform1i(u.uMixCount, channels.length);
      gl.uniform4fv(u.uMixA, a);
      gl.uniform1fv(u.uMixL, l);
      const base = ui.shadows !== 0 || ui.highlights !== 0;
      gl.uniform1i(u.uBase, base ? 1 : 0);
      if (base) {
        const key = [ui.look, ui.temperature, ui.tint, ui.exposure_amt].join();
        if (key !== baseKey) { updateBase(); baseKey = key; }
      }
      pass(0, null, W, H);
    };
    // 测试用：读出画布，行序从上往下
    const read = () => {
      const pixels = new Uint8Array(W * H * 4), out = new Uint8Array(W * H * 4);
      gl.readPixels(0, 0, W, H, gl.RGBA, gl.UNSIGNED_BYTE, pixels);
      for (let row = 0; row < H; row++) out.set(pixels.subarray(row * W * 4, (row + 1) * W * 4), (H - 1 - row) * W * 4);
      return out;
    };
    return { draw, read, width: W, height: H, gl };
  };

  // ---- 界面 ----
  const canvas = root.querySelector(".st-canvas");
  const rows = [...root.querySelectorAll(".st-row")];
  const inputs = Object.fromEntries(rows.map((row) => [row.dataset.key, row.querySelector("input")]));
  const outputs = Object.fromEntries(rows.map((row) => [row.dataset.key, row.querySelector("output")]));
  const names = Object.fromEntries(rows.map((row) => [row.dataset.key, row.querySelector("label").textContent]));
  const lookButtons = [...root.querySelectorAll(".st-look button")];
  const lookNames = Object.fromEntries(lookButtons.map((button) => [button.dataset.look, button.textContent]));
  const compare = root.querySelector(".st-compare");
  const sizeLabel = root.querySelector(".st-size");
  const historyList = root.querySelector(".st-history");
  const chips = root.querySelector(".st-chips");
  const tabs = [...root.querySelectorAll(".st-tabs [role=tab]")];

  const format = (key, value) => {
    if (key === "temperature") return `${Math.max(2000, Math.min(12000, Math.round(5500 * 2 ** (value / 100))))}K`;
    if (key === "exposure_amt") return `${value > 0 ? "+" : ""}${(value / 100).toFixed(2)}`;
    return `${value > 0 ? "+" : ""}${value}`;
  };
  // 历史步骤的用词写在 .studio 的 data 属性里，换语言只改页面
  const text = root.dataset;
  const step = (what) => `${text.color} · ${what}`;
  const clone = (state) => JSON.parse(JSON.stringify(state));
  let state = clone(OPENED);
  let history = [{ label: text.opened, state: clone(ORIGINAL) }, { label: step(lookNames.ops_v2), state: clone(OPENED) }];
  let current = 1;
  let renderer = null;
  let holding = false;
  let queued = false;

  const schedule = () => {
    if (!renderer || queued) return;
    queued = true;
    requestAnimationFrame(() => { queued = false; renderer.draw(holding ? ORIGINAL : state); });
  };
  const paintTrack = (key) => {
    const input = inputs[key];
    if (input.closest("[data-track]")) return;
    const min = +input.min, max = +input.max, at = (value) => ((value - min) / (max - min)) * 100;
    const lo = Math.min(at(0), at(state[key])), hi = Math.max(at(0), at(state[key]));
    input.style.setProperty("--trk", `linear-gradient(90deg, var(--st-track) ${lo}%, var(--st-accent) ${lo}% ${hi}%, var(--st-track) ${hi}%)`);
  };
  const chipFor = {};
  const showValue = (key) => {
    outputs[key].textContent = format(key, state[key]);
    inputs[key].setAttribute("aria-valuetext", format(key, state[key]));
    paintTrack(key);
    const chip = chipFor[key];
    if (chip) { chip.lastChild.textContent = format(key, state[key]); chip.classList.toggle("changed", state[key] !== 0); }
  };
  const sync = () => {
    for (const key of KEYS) { inputs[key].value = state[key]; showValue(key); }
    lookButtons.forEach((button) => button.setAttribute("aria-pressed", String(button.dataset.look === state.look)));
  };
  const renderHistory = () => {
    historyList.replaceChildren(...history.map((entry, i) => {
      const item = document.createElement("li");
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = entry.label;
      button.dataset.step = i;
      if (i === current) button.setAttribute("aria-current", "step");
      if (i > current) button.classList.add("later");
      item.append(button);
      return item;
    }).reverse());
  };
  // 新的一步：从当前这步往后截断；连着调同一个滑块只记一条
  const commit = (label, key = null) => {
    const top = history[current];
    if (key && current === history.length - 1 && top.key === key && current > 0) {
      top.label = label;
      top.state = clone(state);
    } else {
      history = history.slice(0, current + 1);
      history.push({ label, key, state: clone(state) });
      current = history.length - 1;
    }
    renderHistory();
  };

  rows.forEach((row) => {
    const key = row.dataset.key, input = inputs[key];
    input.addEventListener("input", () => { state[key] = +input.value; showValue(key); schedule(); });
    input.addEventListener("change", () => {
      if (state[key] !== history[current].state[key]) commit(step(`${names[key]} ${format(key, state[key])}`), key);
    });
    row.addEventListener("dblclick", () => {
      if (input.disabled || state[key] === 0) return;
      state[key] = 0;
      input.value = 0;
      showValue(key);
      schedule();
      commit(step(`${names[key]} ${format(key, 0)}`), key);
    });
  });
  lookButtons.forEach((button) => button.addEventListener("click", () => {
    if (state.look === button.dataset.look) return;
    state.look = button.dataset.look;
    sync();
    schedule();
    commit(step(lookNames[state.look]));
  }));
  root.querySelector("[data-act=reset]").addEventListener("click", () => {
    state = { ...clone(state), ...zero, color_mixer: null };
    sync();
    schedule();
    commit(step(text.reset));
  });
  root.querySelector("[data-act=author]").addEventListener("click", () => {
    state = clone(AUTHOR);
    sync();
    schedule();
    commit(step(text.author));
  });
  historyList.addEventListener("click", (e) => {
    const button = e.target.closest("button[data-step]");
    if (!button) return;
    current = +button.dataset.step;
    state = clone(history[current].state);
    sync();
    schedule();
    renderHistory();
  });

  // 按住看原片：鼠标、手指、空格和回车都可以
  const hold = (on) => {
    if (holding === on) return;
    holding = on;
    compare.setAttribute("aria-pressed", String(on));
    schedule();
  };
  compare.addEventListener("pointerdown", (e) => { e.preventDefault(); compare.setPointerCapture(e.pointerId); hold(true); });
  for (const type of ["pointerup", "pointercancel", "lostpointercapture"]) compare.addEventListener(type, () => hold(false));
  compare.addEventListener("keydown", (e) => { if ((e.key === " " || e.key === "Enter") && !e.repeat) { e.preventDefault(); hold(true); } });
  compare.addEventListener("keyup", (e) => { if (e.key === " " || e.key === "Enter") hold(false); });
  compare.addEventListener("blur", () => hold(false));
  compare.addEventListener("contextmenu", (e) => e.preventDefault());

  // 星级：只在这一页记着
  const stars = [...root.querySelectorAll(".st-stars button")];
  let rating = 0;
  stars.forEach((star) => star.addEventListener("click", () => {
    rating = rating === +star.dataset.star ? 0 : +star.dataset.star;
    stars.forEach((s) => s.setAttribute("aria-pressed", String(+s.dataset.star <= rating)));
  }));

  // 面板的两页
  const selectTab = (tab) => {
    tabs.forEach((t) => {
      const on = t === tab;
      t.setAttribute("aria-selected", String(on));
      t.tabIndex = on ? 0 : -1;
      document.getElementById(t.getAttribute("aria-controls")).hidden = !on;
    });
  };
  tabs.forEach((tab, i) => {
    tab.addEventListener("click", () => selectTab(tab));
    tab.addEventListener("keydown", (e) => {
      const by = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
      if (!by) return;
      const next = tabs[(i + by + tabs.length) % tabs.length];
      selectTab(next);
      next.focus();
    });
  });

  // 手机：一排参数，选一个，下面一根大滑块
  let active = "exposure_amt";
  // 选中的参数露在一边时，只把这一排横着滚过去，不动页面
  const reveal = (chip) => {
    const box = chips.getBoundingClientRect(), at = chip.getBoundingClientRect();
    if (!box.width) return;
    const pad = parseFloat(getComputedStyle(chips).paddingLeft) || 0;
    const by = at.left < box.left + pad ? at.left - box.left - pad : at.right > box.right - pad ? at.right - box.right + pad : 0;
    if (by) chips.scrollBy({ left: by, behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  };
  const choose = (key) => {
    active = key;
    rows.forEach((row) => row.classList.toggle("on", row.dataset.key === key));
    Object.entries(chipFor).forEach(([k, chip]) => chip.setAttribute("aria-pressed", String(k === key)));
    if (chipFor[key]) reveal(chipFor[key]);
  };
  rows.forEach((row) => {
    const key = row.dataset.key;
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = "st-chip";
    chip.dataset.key = key;
    const name = document.createElement("span");
    name.textContent = names[key];
    const value = document.createElement("b");
    chip.append(name, value);
    chip.addEventListener("click", () => choose(key));
    chipFor[key] = chip;
    chips.append(chip);
  });
  choose(active);

  const start = async () => {
    // 按照片在屏幕上的实际像素挑原片：手机 1000 宽，一般桌面 1600，2K、4K 屏 2400。
    // 手机像素密，放大一点看不出来；电脑屏上只容许放大 5%
    const need = root.querySelector(".st-view").clientWidth * devicePixelRatio;
    const slack = matchMedia("(pointer: coarse)").matches ? 1.25 : 1.05;
    const size = [1000, 1600, 2400].find((width) => width * slack >= need) || 2400;
    const image = new Image();
    image.src = `${root.dataset.src}-${size}.jpg`;
    try {
      await image.decode();
      renderer = createRenderer(canvas, image);
    } catch (error) {
      sizeLabel.textContent = text.noGl;
      return;
    }
    canvas.addEventListener("webglcontextlost", () => { renderer = null; root.classList.remove("live"); });
    sizeLabel.textContent += ` · ${renderer.width}×${renderer.height}`;
    root.querySelectorAll(".studio input, .studio button").forEach((el) => { el.disabled = false; });
    sync();
    renderHistory();
    renderer.draw(state);
    root.classList.add("live");
    if (root.hasAttribute("data-test")) {
      window.OPSStudio = { draw: (ui) => { renderer.draw({ ...ORIGINAL, ...ui }); return renderer.read(); },
        width: renderer.width, height: renderer.height };
      root.dispatchEvent(new Event("ready"));
    }
  };
  if (root.hasAttribute("data-test")) { start(); return; }
  new IntersectionObserver((entries, observer) => {
    if (!entries.some((entry) => entry.isIntersecting)) return;
    observer.disconnect();
    start();
  }, { rootMargin: "600px 0px" }).observe(root);
})();
