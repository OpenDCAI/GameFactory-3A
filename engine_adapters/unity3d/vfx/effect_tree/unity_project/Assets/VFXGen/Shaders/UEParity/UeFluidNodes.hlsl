// Generated from the Custom-node HLSL of the UE fluid master M_VFX_FluidVat — do not edit by hand.
// The UE Custom-node bodies verbatim; Texture2DSample(Level) / Field / Cracks are mapped in UeFluid.shader.
#ifndef UE_FLUID_NODES_INCLUDED
#define UE_FLUID_NODES_INCLUDED
float3 FluidVert(float2 UV, float TreeTime, float3 P0, float3 P1, float3 LP, float3 P2, float3 ST0, float3 ST1, float3 ST2)
{

float fr = saturate((TreeTime - P0.x) / max(P0.y, 1e-3)) * (P0.z - 1.0);
float k0 = floor(fr); float k1 = min(k0 + 1.0, P0.z - 1.0); float fa = fr - k0;
float2 t0 = float2(fmod(k0, P1.x), floor(k0 / P1.x));
float2 t1 = float2(fmod(k1, P1.x), floor(k1 / P1.x));
float4 s = lerp(Texture2DSampleLevel(Field, FieldSampler, (t0 + UV) / P1.x, 0), Texture2DSampleLevel(Field, FieldSampler, (t1 + UV) / P1.x, 0), fa);
float h = s.r * P1.y;
float T = s.g;
float2 vel = (s.ba * 2.0 - 1.0) * P1.z;
float live = saturate((h - 0.3) / 0.5);

float sid = ST0.x;
float spd = saturate(length(vel) / max(P1.z, 1e-3));
float2 dir = spd > 0.02 ? normalize(vel) : float2(0.0, 1.0);
float cyc = max(ST2.y, 0.1);
float ph0 = frac(TreeTime / cyc); float ph1 = frac(TreeTime / cyc + 0.5);
float wA = 1.0 - abs(1.0 - 2.0 * ph0);
float2 off = clamp(vel * cyc, -60.0, 60.0);
float thick = saturate(h / max(P1.y * 0.8, 1e-3));

float2 vp_A = (LP.xy - off * ph0) * ST2.x * 3.5;
float2 vi_A = floor(vp_A); float2 vf_A = frac(vp_A);
float f1_A = 8.0; float id_A = 0.0; float2 rv_A = float2(0, 0);
for (int yy_A = -1; yy_A <= 1; yy_A++) { for (int xx_A = -1; xx_A <= 1; xx_A++) {
  float2 g_A = float2(xx_A, yy_A); float2 q_A = vi_A + g_A;
  float ha_A = frac(sin(dot(q_A, float2(127.1, 311.7))) * 43758.5453);
  float hb_A = frac(sin(dot(q_A, float2(269.5, 183.3))) * 43758.5453);
  float2 r_A = g_A + float2(ha_A, hb_A) - vf_A;
  float d_A = length(r_A);
  if (d_A < f1_A) { f1_A = d_A; id_A = ha_A; rv_A = r_A; }
} }

float2 vp_B = (LP.xy - off * ph1) * ST2.x * 3.5 + 17.3;
float2 vi_B = floor(vp_B); float2 vf_B = frac(vp_B);
float f1_B = 8.0; float id_B = 0.0; float2 rv_B = float2(0, 0);
for (int yy_B = -1; yy_B <= 1; yy_B++) { for (int xx_B = -1; xx_B <= 1; xx_B++) {
  float2 g_B = float2(xx_B, yy_B); float2 q_B = vi_B + g_B;
  float ha_B = frac(sin(dot(q_B, float2(127.1, 311.7))) * 43758.5453);
  float hb_B = frac(sin(dot(q_B, float2(269.5, 183.3))) * 43758.5453);
  float2 r_B = g_B + float2(ha_B, hb_B) - vf_B;
  float d_B = length(r_B);
  if (d_B < f1_B) { f1_B = d_B; id_B = ha_B; rv_B = r_B; }
} }

float2 vp_C = LP.xy * ST2.x * 5.0 + float2(TreeTime * 0.05, 0.0);
float2 vi_C = floor(vp_C); float2 vf_C = frac(vp_C);
float f1_C = 8.0; float id_C = 0.0; float2 rv_C = float2(0, 0);
for (int yy_C = -1; yy_C <= 1; yy_C++) { for (int xx_C = -1; xx_C <= 1; xx_C++) {
  float2 g_C = float2(xx_C, yy_C); float2 q_C = vi_C + g_C;
  float ha_C = frac(sin(dot(q_C, float2(127.1, 311.7))) * 43758.5453);
  float hb_C = frac(sin(dot(q_C, float2(269.5, 183.3))) * 43758.5453);
  float2 r_C = g_C + float2(ha_C, hb_C) - vf_C;
  float d_C = length(r_C);
  if (d_C < f1_C) { f1_C = d_C; id_C = ha_C; rv_C = r_C; }
} }

float cover = saturate(1.25 - T * 1.3);                                        // 越凉浮壳越多
float islA = step(id_A, cover) * smoothstep(0.52, 0.36, f1_A);
float islB = step(id_B, cover) * smoothstep(0.52, 0.36, f1_B);
float crust = islA * wA + islB * (1.0 - wA);
float bph = frac(TreeTime * 0.7 + id_C * 7.13);                                 // 气泡:鼓起 → 破
float brad = 0.12 + 0.33 * bph;
float bub = saturate(1.0 - f1_C / brad) * step(bph, 0.88) * step(0.35, id_C);
float brim = saturate(1.0 - abs(f1_C - brad) / 0.05) * step(bph, 0.88) * step(0.35, id_C);
float lump = saturate(1.0 - f1_C * 1.2);
float2 pr = float2(dot(LP.xy, float2(-dir.y, dir.x)), dot(LP.xy, dir));
float2 lq = LP.xy * 0.008 - float2(0.0, TreeTime * 0.03);                       // 岩浆河 = 原型龟裂(09-24 用户:原型更好):单层裂纹顺流(+y)缓漂,
float lcA = Texture2DSampleLevel(Cracks, CracksSampler, lq, 0).r;                             // 两相流向图混合会叠出双重网纹发糊,不用
float lc2 = Texture2DSampleLevel(Cracks, CracksSampler, LP.xy * 0.008 * 2.1 + float2(0.37, 0.11), 0).r;
float lcr = saturate(lcA + 0.5 * lc2);
float streak = Texture2DSampleLevel(Cracks, CracksSampler, float2(pr.x * ST2.x * 3.0, pr.y * ST2.x * 0.35 - TreeTime * (0.15 + spd * 0.8)), 0).r;

float rel = 0.0;
if (sid > 0.5 && sid < 1.5) rel = (1.0 - lcr) * ST2.z * 0.5;                  // 岩浆河:壳板比裂缝高
else if (sid > 1.5 && sid < 2.5) rel = sqrt(bub) * ST2.z;                        // 毒液:气泡圆顶
else if (sid > 2.5 && sid < 3.5) rel = lump * ST2.z;                             // 黏液:软块
else if (sid > 4.5 && sid < 5.5) rel = (lump - 0.4) * ST2.z;                     // 泥浆:块状起伏
else rel = (streak - 0.3) * ST2.z;                                               // 熔金 / 血 / 水银:顺流涟漪
rel *= smoothstep(2.0, 8.0, h);
return float3(0.0, 0.0, h + rel - (1.0 - live) * 3.0);

}
float FluidMask(float2 UV, float TreeTime, float3 P0, float3 P1)
{

float fr = saturate((TreeTime - P0.x) / max(P0.y, 1e-3)) * (P0.z - 1.0);
float k0 = floor(fr); float k1 = min(k0 + 1.0, P0.z - 1.0); float fa = fr - k0;
float2 t0 = float2(fmod(k0, P1.x), floor(k0 / P1.x));
float2 t1 = float2(fmod(k1, P1.x), floor(k1 / P1.x));
float4 s = lerp(Texture2DSample(Field, FieldSampler, (t0 + UV) / P1.x), Texture2DSample(Field, FieldSampler, (t1 + UV) / P1.x), fa);
float h = s.r * P1.y;
float T = s.g;
float2 vel = (s.ba * 2.0 - 1.0) * P1.z;
float live = saturate((h - 0.3) / 0.5);
return live;
}
float3 FluidNormal(float2 UV, float TreeTime, float3 P0, float3 P1, float3 LP, float3 P2, float3 ST0, float3 ST1, float3 ST2)
{

float fr = saturate((TreeTime - P0.x) / max(P0.y, 1e-3)) * (P0.z - 1.0);
float k0 = floor(fr); float k1 = min(k0 + 1.0, P0.z - 1.0); float fa = fr - k0;
float2 t0 = float2(fmod(k0, P1.x), floor(k0 / P1.x));
float2 t1 = float2(fmod(k1, P1.x), floor(k1 / P1.x));
float4 s = lerp(Texture2DSample(Field, FieldSampler, (t0 + UV) / P1.x), Texture2DSample(Field, FieldSampler, (t1 + UV) / P1.x), fa);
float h = s.r * P1.y;
float T = s.g;
float2 vel = (s.ba * 2.0 - 1.0) * P1.z;
float live = saturate((h - 0.3) / 0.5);

float sid = ST0.x;
float spd = saturate(length(vel) / max(P1.z, 1e-3));
float2 dir = spd > 0.02 ? normalize(vel) : float2(0.0, 1.0);
float cyc = max(ST2.y, 0.1);
float ph0 = frac(TreeTime / cyc); float ph1 = frac(TreeTime / cyc + 0.5);
float wA = 1.0 - abs(1.0 - 2.0 * ph0);
float2 off = clamp(vel * cyc, -60.0, 60.0);
float thick = saturate(h / max(P1.y * 0.8, 1e-3));

float2 vp_A = (LP.xy - off * ph0) * ST2.x * 3.5;
float2 vi_A = floor(vp_A); float2 vf_A = frac(vp_A);
float f1_A = 8.0; float id_A = 0.0; float2 rv_A = float2(0, 0);
for (int yy_A = -1; yy_A <= 1; yy_A++) { for (int xx_A = -1; xx_A <= 1; xx_A++) {
  float2 g_A = float2(xx_A, yy_A); float2 q_A = vi_A + g_A;
  float ha_A = frac(sin(dot(q_A, float2(127.1, 311.7))) * 43758.5453);
  float hb_A = frac(sin(dot(q_A, float2(269.5, 183.3))) * 43758.5453);
  float2 r_A = g_A + float2(ha_A, hb_A) - vf_A;
  float d_A = length(r_A);
  if (d_A < f1_A) { f1_A = d_A; id_A = ha_A; rv_A = r_A; }
} }

float2 vp_B = (LP.xy - off * ph1) * ST2.x * 3.5 + 17.3;
float2 vi_B = floor(vp_B); float2 vf_B = frac(vp_B);
float f1_B = 8.0; float id_B = 0.0; float2 rv_B = float2(0, 0);
for (int yy_B = -1; yy_B <= 1; yy_B++) { for (int xx_B = -1; xx_B <= 1; xx_B++) {
  float2 g_B = float2(xx_B, yy_B); float2 q_B = vi_B + g_B;
  float ha_B = frac(sin(dot(q_B, float2(127.1, 311.7))) * 43758.5453);
  float hb_B = frac(sin(dot(q_B, float2(269.5, 183.3))) * 43758.5453);
  float2 r_B = g_B + float2(ha_B, hb_B) - vf_B;
  float d_B = length(r_B);
  if (d_B < f1_B) { f1_B = d_B; id_B = ha_B; rv_B = r_B; }
} }

float2 vp_C = LP.xy * ST2.x * 5.0 + float2(TreeTime * 0.05, 0.0);
float2 vi_C = floor(vp_C); float2 vf_C = frac(vp_C);
float f1_C = 8.0; float id_C = 0.0; float2 rv_C = float2(0, 0);
for (int yy_C = -1; yy_C <= 1; yy_C++) { for (int xx_C = -1; xx_C <= 1; xx_C++) {
  float2 g_C = float2(xx_C, yy_C); float2 q_C = vi_C + g_C;
  float ha_C = frac(sin(dot(q_C, float2(127.1, 311.7))) * 43758.5453);
  float hb_C = frac(sin(dot(q_C, float2(269.5, 183.3))) * 43758.5453);
  float2 r_C = g_C + float2(ha_C, hb_C) - vf_C;
  float d_C = length(r_C);
  if (d_C < f1_C) { f1_C = d_C; id_C = ha_C; rv_C = r_C; }
} }

float cover = saturate(1.25 - T * 1.3);                                        // 越凉浮壳越多
float islA = step(id_A, cover) * smoothstep(0.52, 0.36, f1_A);
float islB = step(id_B, cover) * smoothstep(0.52, 0.36, f1_B);
float crust = islA * wA + islB * (1.0 - wA);
float bph = frac(TreeTime * 0.7 + id_C * 7.13);                                 // 气泡:鼓起 → 破
float brad = 0.12 + 0.33 * bph;
float bub = saturate(1.0 - f1_C / brad) * step(bph, 0.88) * step(0.35, id_C);
float brim = saturate(1.0 - abs(f1_C - brad) / 0.05) * step(bph, 0.88) * step(0.35, id_C);
float lump = saturate(1.0 - f1_C * 1.2);
float2 pr = float2(dot(LP.xy, float2(-dir.y, dir.x)), dot(LP.xy, dir));
float2 lq = LP.xy * 0.008 - float2(0.0, TreeTime * 0.03);                       // 岩浆河 = 原型龟裂(09-24 用户:原型更好):单层裂纹顺流(+y)缓漂,
float lcA = Texture2DSample(Cracks, CracksSampler, lq).r;                             // 两相流向图混合会叠出双重网纹发糊,不用
float lc2 = Texture2DSample(Cracks, CracksSampler, LP.xy * 0.008 * 2.1 + float2(0.37, 0.11)).r;
float lcr = saturate(lcA + 0.5 * lc2);
float streak = Texture2DSample(Cracks, CracksSampler, float2(pr.x * ST2.x * 3.0, pr.y * ST2.x * 0.35 - TreeTime * (0.15 + spd * 0.8))).r;

float2 d = 1.0 / (P2.xy * P1.x);
float2 c = (t0 + UV) / P1.x;
float hx = (Texture2DSample(Field, FieldSampler, c + float2(d.x, 0)).r - Texture2DSample(Field, FieldSampler, c - float2(d.x, 0)).r) * P1.y;
float hy = (Texture2DSample(Field, FieldSampler, c + float2(0, d.y)).r - Texture2DSample(Field, FieldSampler, c - float2(0, d.y)).r) * P1.y;
float2 n2 = float2(-hx, -hy) * ST0.y;
float k = ST2.z * smoothstep(2.0, 8.0, h);
if (sid > 0.5 && sid < 1.5) {                                                   // 岩浆河:裂缝是凹槽
  float cx = Texture2DSample(Cracks, CracksSampler, lq + float2(0.003, 0)).r - lcA;
  float cy = Texture2DSample(Cracks, CracksSampler, lq + float2(0, 0.003)).r - lcA;
  n2 += float2(cx, cy) * 2.0;
}
else if (sid > 1.5 && sid < 2.5) n2 += -(rv_C / max(brad, 0.05)) * bub * 1.2;
else if (sid > 2.5 && sid < 3.5 || sid > 4.5 && sid < 5.5) n2 += -rv_C * lump * 0.8;
else if (sid > 3.5 && sid < 4.5) {                                                // 血:毛细凹凸(Blood Material 教程:噪声当高度),不走流线
  float bc = Texture2DSample(Cracks, CracksSampler, LP.xy * ST2.x * 2.0).r;
  float bx = Texture2DSample(Cracks, CracksSampler, LP.xy * ST2.x * 2.0 + float2(0.004, 0)).r - bc;
  float by = Texture2DSample(Cracks, CracksSampler, LP.xy * ST2.x * 2.0 + float2(0, 0.004)).r - bc;
  n2 += -float2(bx, by) * 3.0;
}
else {
  float e = 0.01;
  float sx = Texture2DSample(Cracks, CracksSampler, float2((pr.x + 1.0) * ST2.x * 3.0, pr.y * ST2.x * 0.35 - TreeTime * (0.15 + spd * 0.8))).r - streak;
  n2 += float2(-dir.y, dir.x) * sx * (sid > 5.5 ? 1.5 : 0.8);
}
return normalize(float3(n2, 1.0));

}
float3 FluidBase(float2 UV, float TreeTime, float3 P0, float3 P1, float3 LP, float3 P2, float3 ST0, float3 ST1, float3 ST2, float3 DeepC, float3 MainC, float3 HotC, float3 CrustC)
{

float fr = saturate((TreeTime - P0.x) / max(P0.y, 1e-3)) * (P0.z - 1.0);
float k0 = floor(fr); float k1 = min(k0 + 1.0, P0.z - 1.0); float fa = fr - k0;
float2 t0 = float2(fmod(k0, P1.x), floor(k0 / P1.x));
float2 t1 = float2(fmod(k1, P1.x), floor(k1 / P1.x));
float4 s = lerp(Texture2DSample(Field, FieldSampler, (t0 + UV) / P1.x), Texture2DSample(Field, FieldSampler, (t1 + UV) / P1.x), fa);
float h = s.r * P1.y;
float T = s.g;
float2 vel = (s.ba * 2.0 - 1.0) * P1.z;
float live = saturate((h - 0.3) / 0.5);

float sid = ST0.x;
float spd = saturate(length(vel) / max(P1.z, 1e-3));
float2 dir = spd > 0.02 ? normalize(vel) : float2(0.0, 1.0);
float cyc = max(ST2.y, 0.1);
float ph0 = frac(TreeTime / cyc); float ph1 = frac(TreeTime / cyc + 0.5);
float wA = 1.0 - abs(1.0 - 2.0 * ph0);
float2 off = clamp(vel * cyc, -60.0, 60.0);
float thick = saturate(h / max(P1.y * 0.8, 1e-3));

float2 vp_A = (LP.xy - off * ph0) * ST2.x * 3.5;
float2 vi_A = floor(vp_A); float2 vf_A = frac(vp_A);
float f1_A = 8.0; float id_A = 0.0; float2 rv_A = float2(0, 0);
for (int yy_A = -1; yy_A <= 1; yy_A++) { for (int xx_A = -1; xx_A <= 1; xx_A++) {
  float2 g_A = float2(xx_A, yy_A); float2 q_A = vi_A + g_A;
  float ha_A = frac(sin(dot(q_A, float2(127.1, 311.7))) * 43758.5453);
  float hb_A = frac(sin(dot(q_A, float2(269.5, 183.3))) * 43758.5453);
  float2 r_A = g_A + float2(ha_A, hb_A) - vf_A;
  float d_A = length(r_A);
  if (d_A < f1_A) { f1_A = d_A; id_A = ha_A; rv_A = r_A; }
} }

float2 vp_B = (LP.xy - off * ph1) * ST2.x * 3.5 + 17.3;
float2 vi_B = floor(vp_B); float2 vf_B = frac(vp_B);
float f1_B = 8.0; float id_B = 0.0; float2 rv_B = float2(0, 0);
for (int yy_B = -1; yy_B <= 1; yy_B++) { for (int xx_B = -1; xx_B <= 1; xx_B++) {
  float2 g_B = float2(xx_B, yy_B); float2 q_B = vi_B + g_B;
  float ha_B = frac(sin(dot(q_B, float2(127.1, 311.7))) * 43758.5453);
  float hb_B = frac(sin(dot(q_B, float2(269.5, 183.3))) * 43758.5453);
  float2 r_B = g_B + float2(ha_B, hb_B) - vf_B;
  float d_B = length(r_B);
  if (d_B < f1_B) { f1_B = d_B; id_B = ha_B; rv_B = r_B; }
} }

float2 vp_C = LP.xy * ST2.x * 5.0 + float2(TreeTime * 0.05, 0.0);
float2 vi_C = floor(vp_C); float2 vf_C = frac(vp_C);
float f1_C = 8.0; float id_C = 0.0; float2 rv_C = float2(0, 0);
for (int yy_C = -1; yy_C <= 1; yy_C++) { for (int xx_C = -1; xx_C <= 1; xx_C++) {
  float2 g_C = float2(xx_C, yy_C); float2 q_C = vi_C + g_C;
  float ha_C = frac(sin(dot(q_C, float2(127.1, 311.7))) * 43758.5453);
  float hb_C = frac(sin(dot(q_C, float2(269.5, 183.3))) * 43758.5453);
  float2 r_C = g_C + float2(ha_C, hb_C) - vf_C;
  float d_C = length(r_C);
  if (d_C < f1_C) { f1_C = d_C; id_C = ha_C; rv_C = r_C; }
} }

float cover = saturate(1.25 - T * 1.3);                                        // 越凉浮壳越多
float islA = step(id_A, cover) * smoothstep(0.52, 0.36, f1_A);
float islB = step(id_B, cover) * smoothstep(0.52, 0.36, f1_B);
float crust = islA * wA + islB * (1.0 - wA);
float bph = frac(TreeTime * 0.7 + id_C * 7.13);                                 // 气泡:鼓起 → 破
float brad = 0.12 + 0.33 * bph;
float bub = saturate(1.0 - f1_C / brad) * step(bph, 0.88) * step(0.35, id_C);
float brim = saturate(1.0 - abs(f1_C - brad) / 0.05) * step(bph, 0.88) * step(0.35, id_C);
float lump = saturate(1.0 - f1_C * 1.2);
float2 pr = float2(dot(LP.xy, float2(-dir.y, dir.x)), dot(LP.xy, dir));
float2 lq = LP.xy * 0.008 - float2(0.0, TreeTime * 0.03);                       // 岩浆河 = 原型龟裂(09-24 用户:原型更好):单层裂纹顺流(+y)缓漂,
float lcA = Texture2DSample(Cracks, CracksSampler, lq).r;                             // 两相流向图混合会叠出双重网纹发糊,不用
float lc2 = Texture2DSample(Cracks, CracksSampler, LP.xy * 0.008 * 2.1 + float2(0.37, 0.11)).r;
float lcr = saturate(lcA + 0.5 * lc2);
float streak = Texture2DSample(Cracks, CracksSampler, float2(pr.x * ST2.x * 3.0, pr.y * ST2.x * 0.35 - TreeTime * (0.15 + spd * 0.8))).r;

float3 col = MainC;
if (sid < 0.5) col = lerp(MainC * 0.8, MainC, T);                                        // 熔金:金属反射色
else if (sid < 1.5) col = CrustC;                                                         // 岩浆河:整片暗壳(原型)
else if (sid < 2.5) col = lerp(DeepC, MainC, 0.45 + 0.3 * bub);                           // 毒液
else if (sid < 3.5) col = lerp(MainC, DeepC, thick * 0.8);                                // 黏液:越厚越深
else if (sid < 4.5) col = lerp(MainC, DeepC, saturate(thick * 1.4));                      // 血:越厚越暗
else if (sid < 5.5) col = lerp(DeepC, MainC, lump * 0.7 + 0.15);                          // 泥浆
else col = lerp(DeepC, float3(0.9, 0.95, 1.0), saturate((1.0 - smoothstep(0.5, 4.0, h)) * 1.2 + spd * streak * 0.5));   // 水银(原"水",09-24 用户:像水银就叫水银):边缘亮边
return col;

}
float3 FluidEmissive(float2 UV, float TreeTime, float3 P0, float3 P1, float3 LP, float3 P2, float3 ST0, float3 ST1, float3 ST2, float3 DeepC, float3 MainC, float3 HotC, float3 CrustC)
{

float fr = saturate((TreeTime - P0.x) / max(P0.y, 1e-3)) * (P0.z - 1.0);
float k0 = floor(fr); float k1 = min(k0 + 1.0, P0.z - 1.0); float fa = fr - k0;
float2 t0 = float2(fmod(k0, P1.x), floor(k0 / P1.x));
float2 t1 = float2(fmod(k1, P1.x), floor(k1 / P1.x));
float4 s = lerp(Texture2DSample(Field, FieldSampler, (t0 + UV) / P1.x), Texture2DSample(Field, FieldSampler, (t1 + UV) / P1.x), fa);
float h = s.r * P1.y;
float T = s.g;
float2 vel = (s.ba * 2.0 - 1.0) * P1.z;
float live = saturate((h - 0.3) / 0.5);

float sid = ST0.x;
float spd = saturate(length(vel) / max(P1.z, 1e-3));
float2 dir = spd > 0.02 ? normalize(vel) : float2(0.0, 1.0);
float cyc = max(ST2.y, 0.1);
float ph0 = frac(TreeTime / cyc); float ph1 = frac(TreeTime / cyc + 0.5);
float wA = 1.0 - abs(1.0 - 2.0 * ph0);
float2 off = clamp(vel * cyc, -60.0, 60.0);
float thick = saturate(h / max(P1.y * 0.8, 1e-3));

float2 vp_A = (LP.xy - off * ph0) * ST2.x * 3.5;
float2 vi_A = floor(vp_A); float2 vf_A = frac(vp_A);
float f1_A = 8.0; float id_A = 0.0; float2 rv_A = float2(0, 0);
for (int yy_A = -1; yy_A <= 1; yy_A++) { for (int xx_A = -1; xx_A <= 1; xx_A++) {
  float2 g_A = float2(xx_A, yy_A); float2 q_A = vi_A + g_A;
  float ha_A = frac(sin(dot(q_A, float2(127.1, 311.7))) * 43758.5453);
  float hb_A = frac(sin(dot(q_A, float2(269.5, 183.3))) * 43758.5453);
  float2 r_A = g_A + float2(ha_A, hb_A) - vf_A;
  float d_A = length(r_A);
  if (d_A < f1_A) { f1_A = d_A; id_A = ha_A; rv_A = r_A; }
} }

float2 vp_B = (LP.xy - off * ph1) * ST2.x * 3.5 + 17.3;
float2 vi_B = floor(vp_B); float2 vf_B = frac(vp_B);
float f1_B = 8.0; float id_B = 0.0; float2 rv_B = float2(0, 0);
for (int yy_B = -1; yy_B <= 1; yy_B++) { for (int xx_B = -1; xx_B <= 1; xx_B++) {
  float2 g_B = float2(xx_B, yy_B); float2 q_B = vi_B + g_B;
  float ha_B = frac(sin(dot(q_B, float2(127.1, 311.7))) * 43758.5453);
  float hb_B = frac(sin(dot(q_B, float2(269.5, 183.3))) * 43758.5453);
  float2 r_B = g_B + float2(ha_B, hb_B) - vf_B;
  float d_B = length(r_B);
  if (d_B < f1_B) { f1_B = d_B; id_B = ha_B; rv_B = r_B; }
} }

float2 vp_C = LP.xy * ST2.x * 5.0 + float2(TreeTime * 0.05, 0.0);
float2 vi_C = floor(vp_C); float2 vf_C = frac(vp_C);
float f1_C = 8.0; float id_C = 0.0; float2 rv_C = float2(0, 0);
for (int yy_C = -1; yy_C <= 1; yy_C++) { for (int xx_C = -1; xx_C <= 1; xx_C++) {
  float2 g_C = float2(xx_C, yy_C); float2 q_C = vi_C + g_C;
  float ha_C = frac(sin(dot(q_C, float2(127.1, 311.7))) * 43758.5453);
  float hb_C = frac(sin(dot(q_C, float2(269.5, 183.3))) * 43758.5453);
  float2 r_C = g_C + float2(ha_C, hb_C) - vf_C;
  float d_C = length(r_C);
  if (d_C < f1_C) { f1_C = d_C; id_C = ha_C; rv_C = r_C; }
} }

float cover = saturate(1.25 - T * 1.3);                                        // 越凉浮壳越多
float islA = step(id_A, cover) * smoothstep(0.52, 0.36, f1_A);
float islB = step(id_B, cover) * smoothstep(0.52, 0.36, f1_B);
float crust = islA * wA + islB * (1.0 - wA);
float bph = frac(TreeTime * 0.7 + id_C * 7.13);                                 // 气泡:鼓起 → 破
float brad = 0.12 + 0.33 * bph;
float bub = saturate(1.0 - f1_C / brad) * step(bph, 0.88) * step(0.35, id_C);
float brim = saturate(1.0 - abs(f1_C - brad) / 0.05) * step(bph, 0.88) * step(0.35, id_C);
float lump = saturate(1.0 - f1_C * 1.2);
float2 pr = float2(dot(LP.xy, float2(-dir.y, dir.x)), dot(LP.xy, dir));
float2 lq = LP.xy * 0.008 - float2(0.0, TreeTime * 0.03);                       // 岩浆河 = 原型龟裂(09-24 用户:原型更好):单层裂纹顺流(+y)缓漂,
float lcA = Texture2DSample(Cracks, CracksSampler, lq).r;                             // 两相流向图混合会叠出双重网纹发糊,不用
float lc2 = Texture2DSample(Cracks, CracksSampler, LP.xy * 0.008 * 2.1 + float2(0.37, 0.11)).r;
float lcr = saturate(lcA + 0.5 * lc2);
float streak = Texture2DSample(Cracks, CracksSampler, float2(pr.x * ST2.x * 3.0, pr.y * ST2.x * 0.35 - TreeTime * (0.15 + spd * 0.8))).r;

float glow = 0.0; float3 ec = HotC;
if (sid < 0.5) { float tg = saturate((T - 0.6) / 0.4); glow = tg * tg * 0.25 + pow(streak, 4.0) * spd * 0.08; ec = lerp(MainC, HotC, tg); }   // 熔金:只有最热处发光(Flow Map / Chocolate 教程的光泽拉丝)
else if (sid < 1.5) {                                                                                     // 岩浆河:原型公式 —— 裂缝按温度发光,最热处整体泛光
  glow = lcr * saturate(T * 2.2) * 0.85 + pow(T, 3.0) * 0.25 + saturate(T - 0.85) * 2.5;
  ec = lerp(lerp(MainC * 0.35, MainC, saturate(glow * 1.6)), HotC, saturate(glow - 0.6));
}
else if (sid < 2.5) { glow = 0.05 + 0.06 * streak + brim * 1.4; ec = lerp(MainC, HotC, brim); }            // 毒液:底辉 + 泡边
else if (sid > 5.5) { glow = pow(streak, 5.0) * (0.6 + 1.6 * spd) * 2.0 + (1.0 - smoothstep(0.5, 3.0, h)) * 0.35; ec = lerp(MainC, HotC, saturate(spd * 1.5)); }   // 水银(原"水"):Power(噪声,5) 顺流亮线 + 边缘亮边(Waterfall / Water Layer 教程)
return ec * glow * live * P2.z;

}
float3 FluidSurface(float2 UV, float TreeTime, float3 P0, float3 P1, float3 LP, float3 P2, float3 ST0, float3 ST1, float3 ST2)
{

float fr = saturate((TreeTime - P0.x) / max(P0.y, 1e-3)) * (P0.z - 1.0);
float k0 = floor(fr); float k1 = min(k0 + 1.0, P0.z - 1.0); float fa = fr - k0;
float2 t0 = float2(fmod(k0, P1.x), floor(k0 / P1.x));
float2 t1 = float2(fmod(k1, P1.x), floor(k1 / P1.x));
float4 s = lerp(Texture2DSample(Field, FieldSampler, (t0 + UV) / P1.x), Texture2DSample(Field, FieldSampler, (t1 + UV) / P1.x), fa);
float h = s.r * P1.y;
float T = s.g;
float2 vel = (s.ba * 2.0 - 1.0) * P1.z;
float live = saturate((h - 0.3) / 0.5);

float sid = ST0.x;
float spd = saturate(length(vel) / max(P1.z, 1e-3));
float2 dir = spd > 0.02 ? normalize(vel) : float2(0.0, 1.0);
float cyc = max(ST2.y, 0.1);
float ph0 = frac(TreeTime / cyc); float ph1 = frac(TreeTime / cyc + 0.5);
float wA = 1.0 - abs(1.0 - 2.0 * ph0);
float2 off = clamp(vel * cyc, -60.0, 60.0);
float thick = saturate(h / max(P1.y * 0.8, 1e-3));

float2 vp_A = (LP.xy - off * ph0) * ST2.x * 3.5;
float2 vi_A = floor(vp_A); float2 vf_A = frac(vp_A);
float f1_A = 8.0; float id_A = 0.0; float2 rv_A = float2(0, 0);
for (int yy_A = -1; yy_A <= 1; yy_A++) { for (int xx_A = -1; xx_A <= 1; xx_A++) {
  float2 g_A = float2(xx_A, yy_A); float2 q_A = vi_A + g_A;
  float ha_A = frac(sin(dot(q_A, float2(127.1, 311.7))) * 43758.5453);
  float hb_A = frac(sin(dot(q_A, float2(269.5, 183.3))) * 43758.5453);
  float2 r_A = g_A + float2(ha_A, hb_A) - vf_A;
  float d_A = length(r_A);
  if (d_A < f1_A) { f1_A = d_A; id_A = ha_A; rv_A = r_A; }
} }

float2 vp_B = (LP.xy - off * ph1) * ST2.x * 3.5 + 17.3;
float2 vi_B = floor(vp_B); float2 vf_B = frac(vp_B);
float f1_B = 8.0; float id_B = 0.0; float2 rv_B = float2(0, 0);
for (int yy_B = -1; yy_B <= 1; yy_B++) { for (int xx_B = -1; xx_B <= 1; xx_B++) {
  float2 g_B = float2(xx_B, yy_B); float2 q_B = vi_B + g_B;
  float ha_B = frac(sin(dot(q_B, float2(127.1, 311.7))) * 43758.5453);
  float hb_B = frac(sin(dot(q_B, float2(269.5, 183.3))) * 43758.5453);
  float2 r_B = g_B + float2(ha_B, hb_B) - vf_B;
  float d_B = length(r_B);
  if (d_B < f1_B) { f1_B = d_B; id_B = ha_B; rv_B = r_B; }
} }

float2 vp_C = LP.xy * ST2.x * 5.0 + float2(TreeTime * 0.05, 0.0);
float2 vi_C = floor(vp_C); float2 vf_C = frac(vp_C);
float f1_C = 8.0; float id_C = 0.0; float2 rv_C = float2(0, 0);
for (int yy_C = -1; yy_C <= 1; yy_C++) { for (int xx_C = -1; xx_C <= 1; xx_C++) {
  float2 g_C = float2(xx_C, yy_C); float2 q_C = vi_C + g_C;
  float ha_C = frac(sin(dot(q_C, float2(127.1, 311.7))) * 43758.5453);
  float hb_C = frac(sin(dot(q_C, float2(269.5, 183.3))) * 43758.5453);
  float2 r_C = g_C + float2(ha_C, hb_C) - vf_C;
  float d_C = length(r_C);
  if (d_C < f1_C) { f1_C = d_C; id_C = ha_C; rv_C = r_C; }
} }

float cover = saturate(1.25 - T * 1.3);                                        // 越凉浮壳越多
float islA = step(id_A, cover) * smoothstep(0.52, 0.36, f1_A);
float islB = step(id_B, cover) * smoothstep(0.52, 0.36, f1_B);
float crust = islA * wA + islB * (1.0 - wA);
float bph = frac(TreeTime * 0.7 + id_C * 7.13);                                 // 气泡:鼓起 → 破
float brad = 0.12 + 0.33 * bph;
float bub = saturate(1.0 - f1_C / brad) * step(bph, 0.88) * step(0.35, id_C);
float brim = saturate(1.0 - abs(f1_C - brad) / 0.05) * step(bph, 0.88) * step(0.35, id_C);
float lump = saturate(1.0 - f1_C * 1.2);
float2 pr = float2(dot(LP.xy, float2(-dir.y, dir.x)), dot(LP.xy, dir));
float2 lq = LP.xy * 0.008 - float2(0.0, TreeTime * 0.03);                       // 岩浆河 = 原型龟裂(09-24 用户:原型更好):单层裂纹顺流(+y)缓漂,
float lcA = Texture2DSample(Cracks, CracksSampler, lq).r;                             // 两相流向图混合会叠出双重网纹发糊,不用
float lc2 = Texture2DSample(Cracks, CracksSampler, LP.xy * 0.008 * 2.1 + float2(0.37, 0.11)).r;
float lcr = saturate(lcA + 0.5 * lc2);
float streak = Texture2DSample(Cracks, CracksSampler, float2(pr.x * ST2.x * 3.0, pr.y * ST2.x * 0.35 - TreeTime * (0.15 + spd * 0.8))).r;

float r = ST1.x;
if (sid > 0.5 && sid < 1.5) r = lerp(0.9, 0.3, lcr);                                     // 岩浆河:壳粗、裂缝光滑
else if (sid > 5.5) r = lerp(0.04, 0.6, saturate((1.0 - smoothstep(0.5, 3.0, h)) + spd * pow(streak, 3.0)));   // 水银:边缘处变粗
else if (sid > 4.5 && sid < 5.5) r = lerp(0.8, 0.98, lump);                                // 泥浆:干处更粗
return float3(r, ST1.y, ST1.z);

}
#endif
