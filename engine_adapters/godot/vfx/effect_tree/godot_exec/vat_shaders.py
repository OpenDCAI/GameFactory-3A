# -*- coding: utf-8 -*-
"""VAT 流体的 Godot 着色器:逐行移植 UE 母材质的 HLSL(母材质随 UE 工程发布,建母材质的脚本不在本包里)。

  FLUID  ← M_VFX_FluidVat(Masked + DefaultLit):FIELD / COMMON / DETAIL(voro A/B/C)/
           VERT_HLSL / MASK_HLSL / NORMAL_HLSL / BASE_HLSL / EMIS_HLSL / SURF_HLSL
  AIR    ← M_VFX_AirBlob(半透明)/ M_VFX_AirBlobLit(Masked 受光):VAT_ADDR / POS / NRM /
           STYLE_PRE / BUMP / BASE / EMIS / OPAC / SURF
  GOO    ← M_VFX_GooVat / M_VFX_GooOfficial:VAT_HLSL / DEFORM_HLSL / 菲涅尔边光 × LUT

HLSL → Godot 换算约定:
  · 所有公式都在 UE 局部 cm(Z 上)里算:Godot 局部 (X, Y, Z) m = (x_ue, z_ue, y_ue) / 100(common.u2g 同一映射),
    顶点位移 / 法线算完再换回 Godot 轴;actor 缩放 / yaw 由节点 basis 给(= UE 的 Local→World)。
  · HLSL smoothstep(a, b, x) 在 a > b 时照公式算;GLSL 规范里 a ≥ b 未定义,所以统一用自写的 ss()。
  · fmod / frac / lerp / saturate / ddx → mod / fract / mix / clamp / dFdx(参数都非负,fmod 与 mod 同值)。
  · TreeTime(UE 序列时钟,MPC_Tree)= Godot 的场景秒 t(= core 的 t_el + 元素 start);UE 空中流体 / 果冻用引擎 Time 节点,
    这里同样取场景秒(UE 渲染时 Time 的零点与序列开头差多少无从得知,相位可能差一点)。
"""

COMMON_FN = r"""
float ss(float a, float b, float x) { float k = clamp((x - a) / (b - a), 0.0, 1.0); return k * k * (3.0 - 2.0 * k); }
float sat(float x) { return clamp(x, 0.0, 1.0); }
float hsh2(vec2 q, vec2 k) { return fract(sin(dot(q, k)) * 43758.5453); }
float hsh3(vec3 q, vec3 k) { return fract(sin(dot(q, k)) * 43758.5453); }
"""

# ------------------------------------------------------------------------------------------------ 地面流体
FLUID = r"""shader_type spatial;
render_mode cull_back, depth_draw_opaque;
uniform sampler2D field : filter_linear, repeat_disable;
uniform sampler2D cracks : filter_linear_mipmap, repeat_enable;
uniform float t_el = 0.0;
uniform float start = 0.0;
uniform vec3 P0 = vec3(0.0, 3.2, 64.0);      // Start / Dur(烘焙时长 / speed)/ 帧数
uniform vec3 P1 = vec3(8.0, 30.0, 100.0);    // 图集边 / h_max cm / v_max cm/s
uniform vec3 P2 = vec3(66.0, 130.0, 6.0);    // 帧宽 / 帧高 px / 发光增益(6 × intensity)
uniform vec3 ST0 = vec3(1.0, 0.6, 0.0);      // 风格号 / 法线强度
uniform vec3 ST1 = vec3(0.75, 0.0, 0.3);     // 粗糙度 / 金属度 / 高光
uniform vec3 ST2 = vec3(0.008, 1.4, 2.5);    // 细节频率 1/cm / 流向图周期 s / 浮雕 cm
uniform vec3 DeepC = vec3(0.02, 0.0, 0.0);
uniform vec3 MainC = vec3(1.0, 0.1, 0.01);
uniform vec3 HotC = vec3(1.0, 0.63, 0.16);
uniform vec3 CrustC = vec3(0.007, 0.005, 0.005);
uniform float k_emit = 1.0;                  // UE 自发光 → Godot EMISSION(标定见 vat.py K_FLUID_EMIT)
varying vec2 vUV;
varying vec2 vLP;
""" + COMMON_FN + r"""
void voro(vec2 vp, out float f1, out float id, out vec2 rv) {
	vec2 vi = floor(vp); vec2 vf = fract(vp);
	f1 = 8.0; id = 0.0; rv = vec2(0.0);
	for (int yy = -1; yy <= 1; yy++) { for (int xx = -1; xx <= 1; xx++) {
		vec2 g = vec2(float(xx), float(yy)); vec2 q = vi + g;
		float ha = hsh2(q, vec2(127.1, 311.7));
		float hb = hsh2(q, vec2(269.5, 183.3));
		vec2 r = g + vec2(ha, hb) - vf;
		float d = length(r);
		if (d < f1) { f1 = d; id = ha; rv = r; }
	} }
}

// FIELD:两帧插值取场;返回 s,t0 = 第一帧的图集格
vec4 field_s(vec2 uv, float TT, out vec2 t0) {
	float fr = sat((TT - P0.x) / max(P0.y, 1e-3)) * (P0.z - 1.0);
	float k0 = floor(fr); float k1 = min(k0 + 1.0, P0.z - 1.0); float fa = fr - k0;
	t0 = vec2(mod(k0, P1.x), floor(k0 / P1.x));
	vec2 t1 = vec2(mod(k1, P1.x), floor(k1 / P1.x));
	return mix(textureLod(field, (t0 + uv) / P1.x, 0.0), textureLod(field, (t1 + uv) / P1.x, 0.0), fa);
}

struct Det { float h; float T; vec2 vel; float live; float sid; float spd; vec2 dir; float thick;
	float f1C; vec2 rvC; float bub; float brim; float lump; vec2 lq; float lcA; float lcr; float streak; vec2 pr; float brad; };

Det detail(vec2 uv, vec2 LP, float TT, bool vs, out vec2 t0) {
	Det D;
	vec4 s = field_s(uv, TT, t0);
	D.h = s.r * P1.y; D.T = s.g; D.vel = (s.ba * 2.0 - 1.0) * P1.z; D.live = sat((D.h - 0.3) / 0.5);
	D.sid = ST0.x;
	D.spd = sat(length(D.vel) / max(P1.z, 1e-3));
	D.dir = D.spd > 0.02 ? normalize(D.vel) : vec2(0.0, 1.0);
	float cyc = max(ST2.y, 0.1);
	float ph0 = fract(TT / cyc); float ph1 = fract(TT / cyc + 0.5);
	vec2 off = clamp(D.vel * cyc, -60.0, 60.0);
	D.thick = sat(D.h / max(P1.y * 0.8, 1e-3));
	float f1C; float idC; vec2 rvC;
	voro(LP * ST2.x * 5.0 + vec2(TT * 0.05, 0.0), f1C, idC, rvC);
	D.f1C = f1C; D.rvC = rvC;
	float bph = fract(TT * 0.7 + idC * 7.13);
	D.brad = 0.12 + 0.33 * bph;
	D.bub = sat(1.0 - f1C / D.brad) * step(bph, 0.88) * step(0.35, idC);
	D.brim = sat(1.0 - abs(f1C - D.brad) / 0.05) * step(bph, 0.88) * step(0.35, idC);
	D.lump = sat(1.0 - f1C * 1.2);
	D.pr = vec2(dot(LP, vec2(-D.dir.y, D.dir.x)), dot(LP, D.dir));
	D.lq = LP * 0.008 - vec2(0.0, TT * 0.03);
	vec2 c2 = LP * 0.008 * 2.1 + vec2(0.37, 0.11);
	vec2 sk = vec2(D.pr.x * ST2.x * 3.0, D.pr.y * ST2.x * 0.35 - TT * (0.15 + D.spd * 0.8));
	if (vs) {
		D.lcA = textureLod(cracks, D.lq, 0.0).r;
		D.lcr = sat(D.lcA + 0.5 * textureLod(cracks, c2, 0.0).r);
		D.streak = textureLod(cracks, sk, 0.0).r;
	} else {
		D.lcA = texture(cracks, D.lq).r;
		D.lcr = sat(D.lcA + 0.5 * texture(cracks, c2).r);
		D.streak = texture(cracks, sk).r;
	}
	return D;
}

void vertex() {
	vec2 LP = vec2(VERTEX.x, VERTEX.z) * 100.0;                                    // UE 局部 xy(cm)
	vUV = vec2((1.5 + (P2.x - 3.0) * (LP.x + 100.0) / 200.0) / P2.x,               // = fluid_mesh.json 的 UV(帧内坐标,1 px 边)
	           (1.5 + (P2.y - 3.0) * (LP.y + 180.0) / 360.0) / P2.y);
	vLP = LP;
	float TT = t_el + start;
	vec2 t0;
	Det D = detail(vUV, LP, TT, true, t0);
	float rel = 0.0;                                                                 // VERT_HLSL
	if (D.sid > 0.5 && D.sid < 1.5) rel = (1.0 - D.lcr) * ST2.z * 0.5;
	else if (D.sid > 1.5 && D.sid < 2.5) rel = sqrt(D.bub) * ST2.z;
	else if (D.sid > 2.5 && D.sid < 3.5) rel = D.lump * ST2.z;
	else if (D.sid > 4.5 && D.sid < 5.5) rel = (D.lump - 0.4) * ST2.z;
	else rel = (D.streak - 0.3) * ST2.z;
	rel *= ss(2.0, 8.0, D.h);
	VERTEX.y += (D.h + rel - (1.0 - D.live) * 3.0) / 100.0;
}

void fragment() {
	float TT = t_el + start;
	vec2 t0;
	Det D = detail(vUV, vLP, TT, false, t0);
	if (D.live < 0.3333) discard;                                                    // MASK_HLSL(Masked,裁切阈值 UE 缺省 0.3333)
	float sid = D.sid;
	// NORMAL_HLSL(UE 局部,Z 上)
	vec2 d = 1.0 / (P2.xy * P1.x);
	vec2 c = (t0 + vUV) / P1.x;
	float hx = (textureLod(field, c + vec2(d.x, 0.0), 0.0).r - textureLod(field, c - vec2(d.x, 0.0), 0.0).r) * P1.y;
	float hy = (textureLod(field, c + vec2(0.0, d.y), 0.0).r - textureLod(field, c - vec2(0.0, d.y), 0.0).r) * P1.y;
	vec2 n2 = vec2(-hx, -hy) * ST0.y;
	if (sid > 0.5 && sid < 1.5) {
		float cx = texture(cracks, D.lq + vec2(0.003, 0.0)).r - D.lcA;
		float cy = texture(cracks, D.lq + vec2(0.0, 0.003)).r - D.lcA;
		n2 += vec2(cx, cy) * 2.0;
	}
	else if (sid > 1.5 && sid < 2.5) n2 += -(D.rvC / max(D.brad, 0.05)) * D.bub * 1.2;
	else if ((sid > 2.5 && sid < 3.5) || (sid > 4.5 && sid < 5.5)) n2 += -D.rvC * D.lump * 0.8;
	else if (sid > 3.5 && sid < 4.5) {
		float bc = texture(cracks, vLP * ST2.x * 2.0).r;
		float bx = texture(cracks, vLP * ST2.x * 2.0 + vec2(0.004, 0.0)).r - bc;
		float by = texture(cracks, vLP * ST2.x * 2.0 + vec2(0.0, 0.004)).r - bc;
		n2 += -vec2(bx, by) * 3.0;
	}
	else {
		float sx = texture(cracks, vec2((D.pr.x + 1.0) * ST2.x * 3.0, D.pr.y * ST2.x * 0.35 - TT * (0.15 + D.spd * 0.8))).r - D.streak;
		n2 += vec2(-D.dir.y, D.dir.x) * sx * (sid > 5.5 ? 1.5 : 0.8);
	}
	vec3 nu = normalize(vec3(n2, 1.0));
	vec3 nl = vec3(nu.x, nu.z, nu.y);                                                // UE 局部 → Godot 局部
	NORMAL = normalize((VIEW_MATRIX * MODEL_MATRIX * vec4(nl, 0.0)).xyz);
	// BASE_HLSL
	float h = D.h; float T = D.T; float spd = D.spd;
	vec3 col = MainC;
	if (sid < 0.5) col = mix(MainC * 0.8, MainC, T);
	else if (sid < 1.5) col = CrustC;
	else if (sid < 2.5) col = mix(DeepC, MainC, 0.45 + 0.3 * D.bub);
	else if (sid < 3.5) col = mix(MainC, DeepC, D.thick * 0.8);
	else if (sid < 4.5) col = mix(MainC, DeepC, sat(D.thick * 1.4));
	else if (sid < 5.5) col = mix(DeepC, MainC, D.lump * 0.7 + 0.15);
	else col = mix(DeepC, vec3(0.9, 0.95, 1.0), sat((1.0 - ss(0.5, 4.0, h)) * 1.2 + spd * D.streak * 0.5));
	ALBEDO = col;
	// EMIS_HLSL
	float glow = 0.0; vec3 ec = HotC;
	if (sid < 0.5) { float tg = sat((T - 0.6) / 0.4); glow = tg * tg * 0.25 + pow(D.streak, 4.0) * spd * 0.08; ec = mix(MainC, HotC, tg); }
	else if (sid < 1.5) {
		glow = D.lcr * sat(T * 2.2) * 0.85 + pow(T, 3.0) * 0.25 + sat(T - 0.85) * 2.5;
		ec = mix(mix(MainC * 0.35, MainC, sat(glow * 1.6)), HotC, sat(glow - 0.6));
	}
	else if (sid < 2.5) { glow = 0.05 + 0.06 * D.streak + D.brim * 1.4; ec = mix(MainC, HotC, D.brim); }
	else if (sid > 5.5) { glow = pow(D.streak, 5.0) * (0.6 + 1.6 * spd) * 2.0 + (1.0 - ss(0.5, 3.0, h)) * 0.35; ec = mix(MainC, HotC, sat(spd * 1.5)); }
	EMISSION = ec * glow * D.live * P2.z * k_emit;
	// SURF_HLSL
	float r = ST1.x;
	if (sid > 0.5 && sid < 1.5) r = mix(0.9, 0.3, D.lcr);
	else if (sid > 5.5) r = mix(0.04, 0.6, sat((1.0 - ss(0.5, 3.0, h)) + spd * pow(D.streak, 3.0)));
	else if (sid > 4.5 && sid < 5.5) r = mix(0.8, 0.98, D.lump);
	ROUGHNESS = r;
	METALLIC = ST1.y;
	SPECULAR = ST1.z;
}
"""

# ------------------------------------------------------------------------------------------------ 顶点动画(空中流体团 / 果冻)公共寻址
VAT_ADDR = r"""
uniform sampler2D vat_pos : filter_nearest, repeat_disable;
uniform sampler2D vat_nrm : filter_nearest, repeat_disable;
uniform float t_el = 0.0;
uniform float start = 0.0;
uniform vec3 P0 = vec3(0.3333, 96.0, 1.0);   // 播放速率(1/3 × speed)/ 帧数 / 增益
uniform vec3 Meta0 = vec3(0.0);              // offset_min(cm)
uniform vec3 Meta1 = vec3(1.0);              // offset_span(cm)
uniform vec3 Meta3 = vec3(1.0, 1.0, 1.0);    // 顶点数 / 每行列数 / 每帧行数
uniform bool has_nrm = true;
varying vec3 vRP;     // 静止位(UE 局部 cm,不含 WPO)
varying vec3 vNW;     // 法线(Godot 世界)
varying float vSTR;   // 拉伸量
varying vec3 vLPo;    // 含形变的 UE 局部 cm

ivec2 vat_texel(vec2 uv, float TimeIn) {
	float idx = floor(uv.x * 128.0) * 128.0 + floor(uv.y * 128.0);
	float f = floor(fract(TimeIn * P0.x) * P0.y);
	float colsPerRow = Meta3.y; float rowsPerFrame = Meta3.z;
	float rowIn = floor(idx / colsPerRow);
	float colIn = idx - rowIn * colsPerRow;
	return ivec2(int(colIn), int(f * rowsPerFrame + rowIn));
}

// 返回 Godot 局部位移(m);rp / str / lpo / nw 由 vertex() 写进 varying(自定义函数里不写 varying)
vec3 vat_offset(vec3 vtx, vec2 uvv, float TimeIn, out vec3 rp, out float strv, out vec3 nu) {
	ivec2 tx = vat_texel(uvv, TimeIn);
	vec3 s = texelFetch(vat_pos, tx, 0).rgb;
	vec3 off = (s * Meta1 + Meta0) * P0.z;                                           // UE 局部 cm
	rp = vec3(vtx.x, vtx.z, vtx.y) * 100.0;
	strv = sat(length(off) / 25.0);
	nu = has_nrm ? normalize(texelFetch(vat_nrm, tx, 0).rgb * 2.0 - 1.0) : normalize(rp + off + 1e-3);
	return vec3(off.x, off.z, off.y) / 100.0;
}
"""

AIR_HEAD = r"""shader_type spatial;
render_mode {mode};
uniform sampler2D cracks : filter_linear_mipmap, repeat_enable;
uniform vec3 ST0 = vec3(7.0, 1.0, 0.5);
uniform vec3 ST1 = vec3(0.2, 0.0, 0.5);
uniform vec3 ST2 = vec3(0.01, 1.0, 1.0);
uniform vec3 SurfA = vec3(0.3, 0.6, 0.15);
uniform vec3 SurfC = vec3(1.2, 3.0, 0.0);
uniform vec3 OrbP = vec3(0.1, 1.0, 0.0);
uniform vec3 MainC = vec3(0.1, 0.4, 1.0);
uniform vec3 DeepC = vec3(0.02, 0.1, 0.3);
uniform vec3 HotC = vec3(0.8, 0.95, 1.0);
uniform vec3 CrustC = vec3(0.02, 0.02, 0.02);
uniform float k_emit = 1.0;
uniform float env_k = 1.0;
"""

AIR = AIR_HEAD + COMMON_FN + VAT_ADDR + r"""
vec3 to_ue(vec3 g) { return vec3(g.x, g.z, g.y); }

void vertex() {
	vec3 rp; float strv; vec3 nu;
	VERTEX += vat_offset(VERTEX, UV, t_el + start, rp, strv, nu);
	vRP = rp; vSTR = strv;
	vLPo = vec3(VERTEX.x, VERTEX.z, VERTEX.y) * 100.0;
	vNW = normalize((MODEL_MATRIX * vec4(nu.x, nu.z, nu.y, 0.0)).xyz);
}

void fragment() {
	float t = t_el + start;
	float sid = ST0.x;
	vec3 p = vRP;
	vec3 wpg = (INV_VIEW_MATRIX * vec4(VERTEX, 1.0)).xyz;                            // Godot 世界(m)
	vec3 camg = (INV_VIEW_MATRIX * vec4(0.0, 0.0, 0.0, 1.0)).xyz;
	vec3 ng = normalize(vNW);
	vec3 vg = normalize(camg - wpg);
	if (dot(ng, vg) < 0.0) ng = -ng;                                                 // UE 双面:背面朝向视线时翻法线
	vec3 n = to_ue(ng); vec3 v = to_ue(vg);                                            // 以下在 UE 轴(Z 上)里算,公式逐行同 STYLE_PRE
	float facing = sat(abs(dot(n, v)));
	float thick = facing;
	float S = sat(vSTR);
	float f = max(ST2.x, 1e-4);
	vec3 pn = normalize(p + 1e-3);
	vec3 bw = pow(abs(pn), vec3(4.0)); bw /= (bw.x + bw.y + bw.z + 1e-5);
	vec2 dr = vec2(0.0, t * ST2.y * 0.02);
	float lcA = texture(cracks, p.yz * f + dr).r * bw.x + texture(cracks, p.xz * f + dr).r * bw.y + texture(cracks, p.xy * f + dr).r * bw.z;
	vec2 o2 = vec2(0.37, 0.11);
	float lc2 = texture(cracks, p.yz * f * 2.1 + o2).r * bw.x + texture(cracks, p.xz * f * 2.1 + o2).r * bw.y + texture(cracks, p.xy * f * 2.1 + o2).r * bw.z;
	float lcr = sat(lcA + 0.5 * lc2);
	float ang = atan(p.y, p.x);
	float streak = texture(cracks, vec2(ang * 0.6, p.z * f * 0.35 - t * 0.25 * ST2.y)).r;
	vec3 vp = p * f * 3.0 + vec3(0.0, 0.0, -t * ST2.y * (sid > 8.5 ? 1.2 : 0.2));
	vec3 vi = floor(vp); vec3 vf = fract(vp);
	float f1 = 8.0; float idc = 0.0; vec3 rv = vec3(0.0);
	for (int zz = -1; zz <= 1; zz++) { for (int yy = -1; yy <= 1; yy++) { for (int xx = -1; xx <= 1; xx++) {
		vec3 g = vec3(float(xx), float(yy), float(zz)); vec3 q = vi + g;
		float ha = hsh3(q, vec3(127.1, 311.7, 74.7));
		float hb = hsh3(q, vec3(269.5, 183.3, 246.1));
		float hc = hsh3(q, vec3(113.5, 271.9, 124.6));
		vec3 r = g + vec3(ha, hb, hc) - vf; float d = length(r);
		if (d < f1) { f1 = d; idc = ha; rv = r; }
	}}}
	float bph = fract(t * 0.7 + idc * 7.13);
	float brad = 0.12 + 0.33 * bph;
	float bub = sat(1.0 - f1 / brad) * step(bph, 0.88) * step(0.35, idc);
	float brim = sat(1.0 - abs(f1 - brad) / 0.05) * step(bph, 0.88) * step(0.35, idc);
	float lump = sat(1.0 - f1 * 1.2);
	float T = sat(0.35 + 1.6 * S + 0.12 * sin(t * 1.3 + p.z * 0.05));
	vec3 R = reflect(-v, n);
	vec3 env = mix(vec3(0.06, 0.05, 0.045), vec3(0.5, 0.55, 0.62), ss(-0.25, 0.05, R.z));
	env = mix(env, vec3(0.85, 0.92, 1.0), ss(0.2, 0.9, R.z));
	env *= env_k;
	float fr = pow(1.0 - facing, max(SurfC.y, 0.1));
	float pz = p.z / 50.0;
	float L = OrbP.x + OrbP.y * (0.06 * sin(p.x * 0.08 + t * 2.0) + 0.04 * sin(p.y * 0.11 - t * 1.6));
	float liquid = ss(L + 0.02, L - 0.02, pz);
	float surfline = sat(1.0 - abs(pz - L) / 0.025);
	float hgt = 0.0;
	if (sid < 0.5) hgt = streak * 0.3;
	else if (sid < 1.5) hgt = -lcr;
	else if (sid < 2.5) hgt = sqrt(bub);
	else if (sid < 3.5) hgt = lump;
	else if (sid < 4.5) hgt = -lcA * 0.6;
	else if (sid < 5.5) hgt = lump;
	else hgt = streak * 0.2;
	// BUMP_HLSL(Mikkelsen surface gradient;在 Godot 世界 cm 里算,该公式对轴镜像 / 屏幕 y 方向不变)
	vec3 WP = wpg * 100.0;
	vec3 dpdx = dFdx(WP); vec3 dpdy = dFdy(WP);
	float hh = hgt * ST0.y;
	float dhdx = dFdx(hh); float dhdy = dFdy(hh);
	vec3 r1 = cross(dpdy, ng); vec3 r2 = cross(ng, dpdx);
	float det = dot(dpdx, r1);
	vec3 gr = (dhdx * r1 + dhdy * r2) * sign(det);
	vec3 nb = normalize(abs(det) * ng - gr);
	NORMAL = normalize((VIEW_MATRIX * vec4(nb, 0.0)).xyz);
	// BASE_HLSL
	vec3 col = MainC;
	if (sid < 0.5) col = mix(MainC * 0.8, MainC, T);
	else if (sid < 1.5) col = CrustC;
	else if (sid < 2.5) col = mix(DeepC, MainC, 0.45 + 0.3 * bub);
	else if (sid < 3.5) col = mix(MainC, DeepC, thick * 0.8);
	else if (sid < 4.5) col = mix(MainC, DeepC, sat(thick * 1.3));
	else if (sid < 5.5) col = mix(DeepC, MainC, lump * 0.7 + 0.15);
	else if (sid > 8.5) col = mix(HotC, MainC, liquid);
	ALBEDO = col;
	// EMIS_HLSL
	vec3 e = vec3(0.0);
	if (sid < 0.5) { float tg = sat((T - 0.55) / 0.45); e = mix(MainC, HotC, tg) * (tg * tg * 0.35 + pow(streak, 4.0) * 0.12) + env * MainC * ST0.z; }
	else if (sid < 1.5) {
		float glow = lcr * sat(T * 2.2) * 0.85 + pow(T, 3.0) * 0.25 + sat(T - 0.85) * 2.5;
		e = mix(mix(MainC * 0.35, MainC, sat(glow * 1.6)), HotC, sat(glow - 0.6)) * glow;
	}
	else if (sid < 2.5) e = mix(MainC, HotC, brim) * (0.06 + 0.05 * streak + brim * 1.4) + env * 0.04 * ST0.z;
	else if (sid < 3.5) e = MainC * 0.12 * thick + env * 0.05 * ST0.z;
	else if (sid < 4.5) e = MainC * 0.35 * pow(1.0 - thick, 2.0) + env * 0.05 * ST0.z;
	else if (sid < 5.5) e = vec3(0.0);
	else if (sid < 6.5) e = env * ST0.z * vec3(0.92, 0.95, 1.0) + pow(streak, 6.0) * 0.15;
	else if (sid < 8.5) e = MainC * SurfA.z + HotC * fr * SurfC.x + HotC * pow(streak, 5.0) * 0.5 * SurfC.x;
	else {
		float dark = mix(0.35, 1.0, sat((pz + 1.0) / max(L + 1.0, 0.05)));
		float dots = step(0.35, idc) * sat(1.0 - f1 / 0.16);
		e = liquid * (MainC * dark * SurfA.z * 2.0 + HotC * dots * 1.5) + HotC * surfline * 1.2 + HotC * fr * SurfC.x;
	}
	EMISSION = e * ST2.z * k_emit;
	// SURF_HLSL
	float rr = ST1.x;
	if (sid > 0.5 && sid < 1.5) rr = mix(0.9, 0.3, lcr);
	else if (sid > 4.5 && sid < 5.5) rr = mix(0.8, 0.98, lump);
	ROUGHNESS = rr;
	METALLIC = ST1.y;
	SPECULAR = ST1.z;
	{alpha}
}
"""

AIR_ALPHA_TRANSLUCENT = ("if (sid < 8.5) ALPHA = sat(SurfA.x + fr * SurfA.y + pow(streak, 5.0) * 0.2);\n"
                         "\telse ALPHA = sat(mix(0.05 + fr * SurfA.y, 0.88, liquid) + surfline * 0.5);")


def air_shader(lit):
    """lit=True:M_VFX_AirBlobLit(Masked,OpacityMask=1 → 不透明受光);False:M_VFX_AirBlob(Translucent,表面逐像素受光)。都双面。"""
    if lit:
        return AIR.replace("{mode}", "cull_disabled, depth_draw_opaque").replace("{alpha}", "")
    return AIR.replace("{mode}", "cull_disabled, depth_draw_always, blend_mix").replace("{alpha}", AIR_ALPHA_TRANSLUCENT)


# ------------------------------------------------------------------------------------------------ 果冻(goo_vat_local / official_gooball_vat)
GOO = r"""shader_type spatial;
render_mode {mode};
uniform sampler2D lut_tex : source_color, filter_linear, repeat_disable;
uniform float radius_cm = 60.0;
uniform float lut_gain = 1.6;
uniform float intensity = 1.5;
uniform float opacity = 0.82;
uniform float k_emit = 1.0;
""" + COMMON_FN + VAT_ADDR + r"""
void vertex() {
	vec3 rp; float strv; vec3 nu;
	VERTEX += vat_offset(VERTEX, UV, t_el + start, rp, strv, nu);
	vRP = rp; vSTR = strv;
	vLPo = vec3(VERTEX.x, VERTEX.z, VERTEX.y) * 100.0;
}

void fragment() {
	// The UE goo meshes carry zero vertex normals, so in UE the Fresnel term is 1 on every pixel and the lit
	// masters see one constant normal, -(1,1,1)/sqrt(3) in world space (the same vector in Godot axes).
	// Shading therefore varies only with the deformation LUT.
	float rr = length(vLPo) / max(radius_cm, 1e-3);                                 // deformation -> LUT u
	float u = sat(0.5 + (rr - 1.0) * lut_gain);
	vec3 lut = texture(lut_tex, vec2(u, 0.5)).rgb;
	vec3 em = lut * (0.35 + 0.9) * intensity;
	{tail}
}
"""
GOO_UNLIT_TAIL = "ALBEDO = em * k_emit;\n\tALPHA = opacity;"
GOO_LIT_TAIL = ("NORMAL = normalize((VIEW_MATRIX * vec4(-0.57735027, -0.57735027, -0.57735027, 0.0)).xyz);\n"
                "\tALBEDO = lut;\n\tEMISSION = em * 0.12 * k_emit;\n\tROUGHNESS = 0.16;\n\tSPECULAR = 0.7;\n"
                "\tBACKLIGHT = vec3(0.10, 0.42, 0.07) * 0.5;")


def goo_shader(lit):
    if lit:
        return GOO.replace("{mode}", "cull_disabled, depth_draw_opaque").replace("{tail}", GOO_LIT_TAIL)
    return GOO.replace("{mode}", "cull_disabled, depth_draw_always, blend_mix, unshaded").replace("{tail}", GOO_UNLIT_TAIL)
