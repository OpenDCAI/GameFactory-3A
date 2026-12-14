# -*- coding: utf-8 -*-
"""画面层的全屏着色器(Godot spatial,贴在 ctx.camera 前的全屏四边形)。逐段移植 UE:
  调色段      = 相机 PostProcessSettings 的 ColorSaturation / ColorOffset / ColorGain / ColorContrast / VignetteIntensity /
                SceneFringeIntensity(apply_screen_layer 3412–3427 的数值)
  SCREEN 段   = SCREEN_PP_HLSL(tree_compile_agent 2858–2934,M_PP_Screen_v4)
  STYLE 段    = STYLE_HLSL(2689–2846,M_PP_Style_v2)
UE 两张后处理材质都挂在 Scene Color After Tonemapping,按 weighted_blendables 顺序 PP → Style;这里同顺序。
画面来源:一个与舞台相机同位姿的 SubViewport(同一 World,吃舞台 WorldEnvironment 的 ACES / 辉光 / 雾 / 暗角)——
它的输出就是「色调映射之后」的画面,对应 UE 的 PostProcessInput0。scene_tex 加 source_color 解码成线性 [0,1]
(UE after-tonemapping 的 PostProcessInput0 也是线性 LDR:STYLE 的色阶先 pow(1/2.2) 再量化即为此);直接写 ALBEDO,主相机换成线性、
无辉光的环境,输出即原值。
SceneDepth 用主相机的深度图(半透特效不写深度,与 UE 同)。"""

PARAMS_PP = ("RadialStrength", "RadialCX", "RadialCY", "ShockRadius", "ShockWidth", "ShockStrength", "ShockCX", "ShockCY",
             "VigAmount", "VigR", "VigG", "VigB", "Invert", "Pixelate", "Fisheye", "RippleAmp", "RipplePhase",
             "HazeAmp", "HazeCX", "HazeCY", "HazeR", "HazePhase", "EdgeBlur", "GhostAmp", "GhostDX",
             "Noise", "NoiseSeed", "Scan", "ScanPhase", "GlitchAmp", "GlitchSeed", "KeepR", "KeepG", "KeepB", "KeepAmt", "KeepTol")
PARAMS_ST = ("Posterize", "Halftone", "HalftoneSize", "Outline", "OutlineThick", "OutR", "OutG", "OutB", "Ink", "Thermal",
             "Speed", "SpeedCX", "SpeedCY", "SpeedDensity", "SpeedSeed", "Drops", "DropsDensity", "DropsPhase",
             "Frost", "FrostAmt", "Sketch", "FocusDist", "FocusRange", "FocusAmt")
PARAMS_CG = ("Grade", "SatK", "OffR", "OffG", "OffB", "GainR", "GainG", "GainB", "ContrastK", "VigK", "Fringe")
DEFAULTS = {"RadialCX": 0.5, "RadialCY": 0.5, "ShockCX": 0.5, "ShockCY": 0.5, "ShockWidth": 0.08,
            "HazeCX": 0.5, "HazeCY": 0.5, "HazeR": 0.3, "KeepTol": 0.5,
            "HalftoneSize": 0.012, "OutlineThick": 1.5, "SpeedCX": 0.5, "SpeedCY": 0.5, "SpeedDensity": 60.0, "DropsDensity": 8.0,
            "FocusDist": 800.0, "FocusRange": 400.0,
            "SatK": 1.0, "GainR": 1.0, "GainG": 1.0, "GainB": 1.0, "ContrastK": 1.0, "VigK": 0.4}

SHADER = r'''shader_type spatial;
render_mode unshaded, blend_mix, depth_test_disabled, depth_draw_never, cull_disabled, skip_vertex_transform, fog_disabled, shadows_disabled;
uniform sampler2D scene_tex : source_color, filter_linear, repeat_disable;
uniform sampler2D depth_tex : hint_depth_texture, filter_nearest, repeat_disable;
uniform float flip_y = 0.0;
%(uniforms)s
float lum3(vec3 c) { return dot(c, vec3(0.299, 0.587, 0.114)); }
vec3 to_lin(vec3 c) { return mix(c / 12.92, pow((c + 0.055) / 1.055, vec3(2.4)), step(0.04045, c)); }
vec3 to_srgb(vec3 c) { c = max(c, vec3(0.0)); return mix(c * 12.92, 1.055 * pow(c, vec3(1.0 / 2.4)) - 0.055, step(0.0031308, c)); }
// linear sRGB (D65) <-> ACES AP1 (D60), the matrices of UE's tonemapper
const mat3 SRGB_2_AP1 = mat3(vec3(0.6131915, 0.0702069, 0.0206189), vec3(0.3395121, 0.9163358, 0.1095673), vec3(0.0473663, 0.0134500, 0.8696067));
const mat3 AP1_2_SRGB = mat3(vec3(1.7047909, -0.1302636, -0.0240089), vec3(-0.6216897, 1.1408284, -0.1289996), vec3(-0.0832421, -0.0105496, 1.1532481));
const float TA = 0.0245786; const float TB = 0.000090537; const float TC = 0.983729; const float TD = 0.432951; const float TE = 0.238081;
float tm_raw(float x) { x = max(x, 0.0) * 1.8; return (x * (x + TA) - TB) / (x * (TC * x + TD) + TE); }
float tm(float x) { return tm_raw(x) / tm_raw(6.0); }
float itm(float yv) {
  float y = clamp(yv, 0.0, 0.999) * tm_raw(6.0);
  float a = TC * y - 1.0; float b = TD * y - TA; float cc = TE * y + TB;
  return max((-b - sqrt(max(b * b - 4.0 * a * cc, 0.0))) / (2.0 * a), 0.0) / 1.8;
}
// UE 的 SceneTextureLookup(uv, 14):调色段之后的画面(调色是相机 PostProcessSettings,在材质之前)
vec3 grade(vec2 uv) {
  vec2 su = vec2(uv.x, mix(uv.y, 1.0 - uv.y, flip_y));
  vec3 c;
  if (Fringe > 0.0) {
    vec2 d = uv - 0.5;
    float k = Fringe * 0.0025;
    c = vec3(texture(scene_tex, su + vec2(d.x, d.y * (1.0 - 2.0 * flip_y)) * k).r, texture(scene_tex, su).g,
             texture(scene_tex, su - vec2(d.x, d.y * (1.0 - 2.0 * flip_y)) * k).b);
  } else {
    c = texture(scene_tex, su).rgb;
  }
  if (Grade < 0.5) return c;
  // UE 的调色在色调映射之前(HDR 线性):用舞台 ACES 曲线(Godot tonemap_aces,white 6,不含色域矩阵)逐通道反解回 HDR,调完再映射回去
  vec3 l = vec3(itm(c.r), itm(c.g), itm(c.b));
  // UE ColorCorrect (PostProcessCombineLUTs) works in AP1, the working space of its ACES tonemapper, in this order:
  // saturation (AP1 luma), contrast, gain and offset. An offset applied in sRGB primaries tints much less.
  vec3 a = SRGB_2_AP1 * l;
  float y = dot(a, vec3(0.2722287, 0.6740818, 0.0536895));
  a = max(mix(vec3(y), a, SatK), vec3(0.0));
  if (ContrastK != 1.0) a = pow(max(a, vec3(0.0)) / 0.18, vec3(ContrastK)) * 0.18;
  a = a * vec3(GainR, GainG, GainB) + vec3(OffR, OffG, OffB);
  l = max(AP1_2_SRGB * a, vec3(0.0));
  if (VigK > 0.4001) {
    vec2 p1 = (uv - 0.5) * 2.0 * VigK; vec2 p0 = (uv - 0.5) * 2.0 * 0.4;
    float m1 = 1.0 / (1.0 + dot(p1, p1)); float m0 = 1.0 / (1.0 + dot(p0, p0));
    l *= (m1 * m1) / (m0 * m0);
  }
  l = vec3(tm(l.r), tm(l.g), tm(l.b));
  return clamp(l, 0.0, 1.0);
}
float scene_depth_cm(vec2 uv, mat4 inv_proj) {
  float z = texture(depth_tex, uv).r;
  vec4 v = inv_proj * vec4(uv * 2.0 - 1.0, z, 1.0);
  return -v.z / v.w * 100.0;
}
void vertex() { POSITION = vec4(VERTEX.xy * 2.0, 0.0, 1.0); }
void fragment() {
  vec2 uv0 = SCREEN_UV;
  mat4 ip = INV_PROJECTION_MATRIX;
  // ======================= SCREEN_PP(M_PP_Screen_v4)=======================
  vec2 c = vec2(0.5, 0.5);
  vec2 uv = uv0;
  { vec2 d = uv - c; float r2 = dot(d, d); uv = c + d * (1.0 - Fisheye * 1.0 * r2); }
  uv += RippleAmp * 0.012 * vec2(sin(uv.y * 38.0 + RipplePhase), cos(uv.x * 31.0 + RipplePhase * 1.3));
  { vec2 d = uv - vec2(HazeCX, HazeCY); float m = 1.0 - smoothstep(HazeR * 0.5, HazeR, length(d));
    uv += m * HazeAmp * 0.008 * vec2(sin(uv.y * 70.0 + HazePhase * 9.0), sin(uv.x * 55.0 + HazePhase * 6.0) * 0.5); }
  float ring = 0.0;
  { vec2 d2 = uv - vec2(ShockCX, ShockCY); float r2 = length(d2);
    ring = exp(-pow((r2 - ShockRadius) / max(ShockWidth, 1e-3), 2.0));
    uv -= (d2 / max(r2, 1e-4)) * ring * ShockStrength * 0.06; }
  float gband = 0.0;
  if (GlitchAmp > 0.0) {
    float band = floor(uv.y * 14.0);
    float h = fract(sin(band * 12.9898 + GlitchSeed * 78.233) * 43758.5453);
    gband = step(1.0 - GlitchAmp * 0.55, h);
    uv.x += gband * (h - 0.5) * 0.12 * GlitchAmp;
  }
  if (Pixelate > 0.0) uv = (floor(uv / Pixelate) + 0.5) * Pixelate;
  vec3 col = vec3(0.0);
  vec2 d1 = uv - vec2(RadialCX, RadialCY);
  float edge0 = EdgeBlur * smoothstep(0.15, 0.7, length(uv0 - c)) * 0.05;
  if (RadialStrength > 0.0 || EdgeBlur > 0.0) {
    for (int i = 0; i < 12; i++) {
      float tq = float(i) / 11.0;
      float a = tq * 6.2831853;
      vec2 suv = uv - d1 * RadialStrength * 0.25 * tq + vec2(cos(a), sin(a)) * edge0 * (0.5 + 0.5 * fract(tq * 3.7));
      col += grade(clamp(suv, 0.0, 1.0));
    }
    col /= 12.0;
  } else {
    col = grade(clamp(uv, 0.0, 1.0));
  }
  if (GhostAmp > 0.0) {
    vec2 g = vec2(GhostDX, 0.0);
    vec3 c1 = grade(clamp(uv + g, 0.0, 1.0));
    vec3 c2 = grade(clamp(uv - g, 0.0, 1.0));
    col = mix(col, (col + c1 + c2) / 3.0, GhostAmp);
  }
  col *= 1.0 + ring * ShockStrength * 0.25;
  if (KeepAmt > 0.0) {
    vec3 kc = vec3(KeepR, KeepG, KeepB);
    float lum = lum3(col);
    float cmax = max(col.r, max(col.g, col.b)); float cmin = min(col.r, min(col.g, col.b)); float cs = cmax - cmin;
    float h = 0.0;
    if (cs > 1e-4) { if (cmax == col.r) h = (col.g - col.b) / cs; else if (cmax == col.g) h = 2.0 + (col.b - col.r) / cs; else h = 4.0 + (col.r - col.g) / cs; }
    h = fract(h / 6.0 + 1.0);
    float kmax = max(kc.r, max(kc.g, kc.b)); float kmin = min(kc.r, min(kc.g, kc.b)); float ks = kmax - kmin; float hk = 0.0;
    if (ks > 1e-4) { if (kmax == kc.r) hk = (kc.g - kc.b) / ks; else if (kmax == kc.g) hk = 2.0 + (kc.b - kc.r) / ks; else hk = 4.0 + (kc.r - kc.g) / ks; }
    hk = fract(hk / 6.0 + 1.0);
    float hd = abs(h - hk); hd = min(hd, 1.0 - hd);
    float keep = (1.0 - smoothstep(KeepTol * 0.08, KeepTol * 0.17, hd)) * smoothstep(0.06, 0.18, cs / max(cmax, 1e-3)) * smoothstep(0.25, 0.5, cmax);
    col = mix(col, mix(vec3(lum), col, keep), KeepAmt);
  }
  col = mix(col, 1.0 - col, Invert);
  col = mix(col, vec3(fract(GlitchSeed * 3.1), 1.0 - fract(GlitchSeed * 3.1), 0.2), gband * GlitchAmp * 0.35);
  { float v = smoothstep(0.3, 0.85, length(uv0 - c)); col = mix(col, vec3(VigR, VigG, VigB), v * VigAmount); }
  { float n = fract(sin(dot(uv0 * 1000.0 + NoiseSeed, vec2(12.9898, 78.233))) * 43758.5453);
    col += (n - 0.5) * Noise * 0.45;
    col *= 1.0 - Scan * 0.35 * (0.5 + 0.5 * sin(uv0.y * 620.0 + ScanPhase)); }
  col = clamp(col, 0.0, 1.0);
%(style)s
  ALBEDO = clamp(col, 0.0, 1.0);
  ALPHA = 1.0;
}
'''

# STYLE 段:输入 = SCREEN 段的输出。UE 里 Style 是第二张材质,PostProcessInput0 = 第一张的输出;这里没有中间缓冲,
# 邻域采样(描边 / 冰霜 / 景深 / 水墨)改采 grade()(第一张材质之前的画面)—— SCREEN 段全 0 时两者相同。
STYLE = r'''
  {
  vec3 base = col;
  float px = 1.0 / 768.0;
  float lum0 = lum3(base);
  float dropMask = 0.0; vec2 dropOff = vec2(0.0); float rim = 0.0;
  if (Drops > 0.0) {
    for (int L = 0; L < 2; L++) {
      float dens = DropsDensity * (L == 0 ? 1.0 : 1.6);
      vec2 g = uv0 * vec2(dens, dens * 1.3);
      vec2 cell = floor(g);
      float h1 = fract(sin(dot(cell, vec2(12.9898, 78.233)) + float(L) * 3.7) * 43758.5453);
      float h2 = fract(sin(dot(cell, vec2(39.346, 11.135)) + float(L) * 1.3) * 24634.6345);
      if (h1 < Drops * 0.45) {
        float slide = fract(DropsPhase * (0.08 + 0.12 * h2) + h1);
        vec2 fc = fract(g) - vec2(0.25 + 0.5 * h2, 0.15 + 0.7 * slide);
        float rad = 0.10 + 0.14 * h2;
        float d = length(fc / vec2(0.8, 1.3));
        float m = 1.0 - smoothstep(rad * 0.85, rad, d);
        dropMask = max(dropMask, m);
        dropOff += m * fc * 1.8 / dens;
        rim = max(rim, smoothstep(rad * 0.7, rad * 0.9, d) * m);
      }
    }
  }
  float frost = 0.0;
  if (Frost > 0.0) {
    float edgeD = min(min(uv0.x, 1.0 - uv0.x), min(uv0.y, 1.0 - uv0.y));
    float n = 0.0; float amp = 0.55; vec2 q = uv0 * 6.0;
    for (int o = 0; o < 3; o++) {
      vec2 ip2 = floor(q); vec2 fp = fract(q); fp = fp * fp * (3.0 - 2.0 * fp);
      float a0 = fract(sin(dot(ip2, vec2(127.1, 311.7))) * 43758.5453);
      float a1 = fract(sin(dot(ip2 + vec2(1, 0), vec2(127.1, 311.7))) * 43758.5453);
      float a2 = fract(sin(dot(ip2 + vec2(0, 1), vec2(127.1, 311.7))) * 43758.5453);
      float a3 = fract(sin(dot(ip2 + vec2(1, 1), vec2(127.1, 311.7))) * 43758.5453);
      n += amp * mix(mix(a0, a1, fp.x), mix(a2, a3, fp.x), fp.y);
      q *= 2.2; amp *= 0.5;
    }
    frost = (1.0 - smoothstep(Frost - 0.25, Frost, edgeD + (n - 0.45) * 0.35)) * FrostAmt;
  }
  vec2 uvS = uv0 + dropOff;
  vec3 sc = (Drops > 0.0) ? grade(clamp(uvS, 0.0, 1.0)) : base;
  if (FocusAmt > 0.0) {
    float dep = scene_depth_cm(uv0, ip);
    float coc = FocusAmt * smoothstep(0.0, max(FocusRange, 1.0), abs(dep - FocusDist)) * 0.02;
    if (coc > 1e-4) {
      vec3 acc = sc;
      for (int k = 0; k < 12; k++) {
        float a = float(k) * 0.5236; float rr = (0.4 + 0.6 * fract(float(k) * 0.618)) * coc;
        acc += grade(clamp(uv0 + vec2(cos(a), sin(a)) * rr, 0.0, 1.0));
      }
      sc = acc / 13.0;
    }
  }
  if (frost > 0.0) {
    vec3 b = sc;
    b += grade(clamp(uvS + vec2(4.0 * px, 1.0 * px), 0.0, 1.0));
    b += grade(clamp(uvS - vec2(4.0 * px, 1.0 * px), 0.0, 1.0));
    b += grade(clamp(uvS + vec2(1.0 * px, 4.0 * px), 0.0, 1.0));
    b += grade(clamp(uvS - vec2(1.0 * px, 4.0 * px), 0.0, 1.0));
    b /= 5.0;
    sc = mix(sc, b * 0.5 + vec3(0.42, 0.47, 0.52), clamp(frost, 0.0, 1.0));
  }
  sc = mix(sc, sc * 1.08 + rim * 0.18, dropMask * Drops);
  float subj = 0.0;
  if (Posterize >= 2.0) {
    vec3 gq = pow(max(sc, vec3(1e-4)), vec3(1.0 / 2.2));
    gq = floor(gq * Posterize + 0.5) / Posterize;
    sc = pow(gq, vec3(2.2));
  }
  if (Halftone > 0.0) {
    float lum = pow(lum3(sc), 0.5);
    vec2 g = uv0 / HalftoneSize;
    vec2 fc = fract(g) - 0.5;
    float r = length(fc);
    float dark = clamp((0.7 - lum) / 0.7, 0.0, 1.0);
    float dot_ = 1.0 - smoothstep(dark * 0.5 - 0.05, dark * 0.5 + 0.05, r);
    sc = mix(sc, sc * (1.0 - dot_ * 0.85), Halftone);
  }
  float edge = 0.0;
  if (Outline > 0.0 || Ink > 0.0 || Sketch > 0.0) {
    float tq = OutlineThick * px;
    float dC = scene_depth_cm(uv0, ip);
    float dL = scene_depth_cm(uv0 - vec2(tq, 0.0), ip); float dR = scene_depth_cm(uv0 + vec2(tq, 0.0), ip);
    float dU = scene_depth_cm(uv0 - vec2(0.0, tq), ip); float dD = scene_depth_cm(uv0 + vec2(0.0, tq), ip);
    float de = (abs(dL - dR) + abs(dU - dD)) / max(dC, 1.0);
    float lL = lum3(grade(uv0 - vec2(tq, 0.0))); float lR = lum3(grade(uv0 + vec2(tq, 0.0)));
    float lU = lum3(grade(uv0 - vec2(0.0, tq))); float lD = lum3(grade(uv0 + vec2(0.0, tq)));
    float ce = abs(lL - lR) + abs(lU - lD);
    edge = clamp(smoothstep(0.008, 0.04, de) + smoothstep(0.08, 0.22, ce), 0.0, 1.0);
  }
  if (Outline > 0.0) sc = mix(sc, vec3(OutR, OutG, OutB), edge * Outline);
  if (Ink > 0.0) {
    float lum = lum3(sc);
    float wash = pow(clamp(lum * 1.15, 0.0, 1.0), 1.4);
    float t2 = OutlineThick * px * 2.5;
    float e2 = edge;
    e2 = max(e2, 0.6 * clamp(abs(lum3(grade(clamp(uv0 + vec2(t2, t2), 0.0, 1.0))) - lum0) * 4.0, 0.0, 1.0));
    float paper = fract(sin(dot(floor(uv0 * 300.0), vec2(12.9898, 78.233))) * 43758.5453) * 0.08;
    vec3 ink = vec3(0.93, 0.9, 0.84) * (0.35 + 0.65 * wash) - e2 * 0.7 - paper;
    sc = mix(sc, clamp(ink, 0.0, 1.0), Ink);
  }
  if (Sketch > 0.0) {
    float lum = pow(lum3(sc), 0.45);
    float h1 = step(0.6, fract((uv0.x + uv0.y) * 90.0)) * (1.0 - smoothstep(0.35, 0.55, lum));
    float h2 = step(0.6, fract((uv0.x - uv0.y) * 90.0)) * (1.0 - smoothstep(0.12, 0.3, lum));
    vec3 sk = vec3(0.96, 0.95, 0.9) - edge * 0.85 - h1 * 0.28 - h2 * 0.3;
    sc = mix(sc, clamp(sk, 0.0, 1.0), Sketch);
  }
  if (Thermal > 0.0) {
    float lum = lum3(sc);
    float tt2 = max(lum, subj * 0.78);
    vec3 c0 = vec3(0.02, 0.03, 0.35); vec3 c1 = vec3(0.45, 0.05, 0.5); vec3 c2 = vec3(1.0, 0.45, 0.05); vec3 c3 = vec3(1.0, 1.0, 0.85);
    vec3 th = tt2 < 0.33 ? mix(c0, c1, tt2 / 0.33) : (tt2 < 0.66 ? mix(c1, c2, (tt2 - 0.33) / 0.33) : mix(c2, c3, (tt2 - 0.66) / 0.34));
    sc = mix(sc, th, Thermal);
  }
  if (Speed > 0.0) {
    vec2 d = uv0 - vec2(SpeedCX, SpeedCY);
    float ang = atan(d.y, d.x) / 6.2831853 + 0.5;
    float r = length(d);
    float idx = floor(ang * SpeedDensity + SpeedSeed);
    float h = fract(sin(idx * 12.9898 + SpeedSeed * 3.1) * 43758.5453);
    float h2 = fract(sin(idx * 78.233) * 24634.6345);
    float line_ = step(0.55, fract(ang * SpeedDensity + SpeedSeed)) * step(0.35 + h2 * 0.2, r + h * 0.15);
    vec3 lc = h > 0.5 ? vec3(0.0) : vec3(1.0);
    sc = mix(sc, lc, line_ * Speed * 0.85 * smoothstep(0.25, 0.45, r));
  }
  col = clamp(sc, 0.0, 1.0);
  }
'''


def shader_code(style):
    names = PARAMS_PP + PARAMS_CG + (PARAMS_ST if style else ())
    uni = "\n".join(f"uniform float {k} = {float(DEFAULTS.get(k, 0.0)):.4f};" for k in names)
    return SHADER % {"uniforms": uni, "style": STYLE if style else ""}
