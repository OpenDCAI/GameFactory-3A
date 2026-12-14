// Port of M_VFX_Points (executor_ue/engine/ue_render/tree_compile_b.py): every card is a degenerate quad (4 coincident
// vertices) expanded toward the camera in the vertex shader. Both Custom nodes (WPO and pixel) run
// verbatim in UE world space (cm, Z up): positions and the camera basis are converted on the way in
// and the offset on the way out, so the per-card identity hash idx = frac(sin(dot(WorldPos*0.01,...)))
// sees exactly the numbers UE saw. Always unlit; additive (One One, colour x opacity) or translucent.
Shader "VFXGen/UEParity/Points"
{
    Properties
    {
        _LUTTex("LUTTex", 2D) = "white" {}
        _StructTex("StructTex", 2D) = "white" {}
        _P4("P4 Start GatherDur Spread", Vector) = (0, 1.5, 0.8, 0)
        _P5("P5 Size Jitter Settle", Vector) = (6, 3, 0.15, 0)
        _P6("P6 FadeBottom Zmin Zrange", Vector) = (0.12, 0, 400, 0)
        _P7("P7 Rise Period Wander", Vector) = (0, 1, 0, 0)
        _P8("P8 FbCols FbRows FbFps", Vector) = (0, 0, 0, 0)
        _P9("P9 velocity cm/s", Vector) = (0, 0, 0, 0)
        _P10("P10 Grav Drag OrbW", Vector) = (0, 0, 0, 0)
        _P11("P11 Tum Pulse GrowFrom", Vector) = (0, 0, 0, 0)
        _P12("P12 Radial GrowDur Side", Vector) = (0, 0, 0, 0)
        _P13("P13 GrowDelay GrowTo Trail", Vector) = (0, 0, 0, 0)
        _P14("P14 CurveMode Total", Vector) = (0, 0, 0, 0)
        _P15("P15 FaceVel Stretch", Vector) = (0, 0, 0, 0)
        _P16("P16 RotRand SizeJit ContentScale", Vector) = (0, 0, 1, 0)
        _P17("P17 LifeG0 LifeG1 RotRate", Vector) = (1, 1, 0, 0)
        _P18("P18 respawn range cm", Vector) = (0, 0, 0, 0)
        _P19("P19 flow amp, freq, taper", Vector) = (0, 0, 0, 0)
        _P20("P20 card opacity, edge inset", Vector) = (1, 0, 0, 0)
        _P21("P21 scroll u, v; distortion", Vector) = (0, 0, 0, 0)
        _P22("P22 flicker rate, amount; dissolve", Vector) = (0, 0, 0, 0)
        _P23("P23 posterize steps; reveal mode, seconds", Vector) = (0, 0, 0, 0)
        _P24("P24 rim gain, power; dissipate delay", Vector) = (0, 0, 0, 0)
        _P25("P25 arc start (UE cm)", Vector) = (0, 0, 0, 0)
        _P26("P26 arc seconds, height cm, stagger", Vector) = (0, 0, 0, 0)
        _P27("P27 polar sweep mode, seconds or turns/s, amount", Vector) = (0, 0, 0, 0)
        _P28("P28 path on, speed, once", Vector) = (0, 0, 0, 0)
        _P29("P29 path start, stagger; gather strength", Vector) = (0, 0, 0, 0)
        _P30("P30 path body length, head start", Vector) = (0, 0, 0, 0)
        _P31("P31 lit approx on, ambient", Vector) = (0, 0, 0, 0)
        _F0("F0 path point (UE cm)", Vector) = (0, 0, 0, 0)
        _F1("F1 path point (UE cm)", Vector) = (0, 0, 0, 0)
        _F2("F2 path point (UE cm)", Vector) = (0, 0, 0, 0)
        _F3("F3 path point (UE cm)", Vector) = (0, 0, 0, 0)
        _F4("F4 path point (UE cm)", Vector) = (0, 0, 0, 0)
        _F5("F5 path point (UE cm)", Vector) = (0, 0, 0, 0)
        _F6("F6 path point (UE cm)", Vector) = (0, 0, 0, 0)
        _F7("F7 path point (UE cm)", Vector) = (0, 0, 0, 0)
        _F8("F8 path point (UE cm)", Vector) = (0, 0, 0, 0)
        _F9("F9 path point (UE cm)", Vector) = (0, 0, 0, 0)
        _F10("F10 path point (UE cm)", Vector) = (0, 0, 0, 0)
        _F11("F11 path point (UE cm)", Vector) = (0, 0, 0, 0)
        _F12("F12 path point (UE cm)", Vector) = (0, 0, 0, 0)
        _F13("F13 path point (UE cm)", Vector) = (0, 0, 0, 0)
        _F14("F14 path point (UE cm)", Vector) = (0, 0, 0, 0)
        _F15("F15 path point (UE cm)", Vector) = (0, 0, 0, 0)
        _GatherFrom("GatherFrom (UE cm)", Vector) = (0, 0, 0, 0)
        _OrbitCenter("OrbitCenter (UE cm)", Vector) = (0, 0, 0, 0)
        _Scatter("Scatter", Float) = 0
        _UseTex("UseTex", Float) = 0
        _Intensity("Intensity", Float) = 3
        _Additive("Additive", Float) = 1
        _SrcBlend("SrcBlend", Float) = 1
        _DstBlend("DstBlend", Float) = 1
    }
    SubShader
    {
        Tags { "RenderType" = "Transparent" "Queue" = "Transparent" "RenderPipeline" = "UniversalPipeline" "IgnoreProjector" = "True" }
        Pass
        {
            Name "UEPoints"
            Tags { "LightMode" = "UniversalForward" }
            Blend [_SrcBlend] [_DstBlend]
            ZWrite Off
            Cull Off

            HLSLPROGRAM
            #pragma vertex vert
            #pragma fragment frag
            #pragma target 4.5
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl"
            #include "UeParityCommon.hlsl"
            // Soft particles (UE DepthFade, extended preset): opacity fades out over _UeSoftFade metres in front of the opaque
            // scene. A global set by the renderer; 0 = off.
            float _UeSoftFade;
            TEXTURE2D(_UeSceneDepthM); SAMPLER(sampler_UeSceneDepthM);
            float UeSoftFade(float4 positionCS)
            {
                if (_UeSoftFade <= 0.0) return 1.0;
                float scene = SAMPLE_TEXTURE2D(_UeSceneDepthM, sampler_UeSceneDepthM, positionCS.xy / _ScaledScreenParams.xy).r;
                return saturate((scene - LinearEyeDepth(positionCS.z, _ZBufferParams)) / _UeSoftFade);
            }

            TEXTURE2D(_LUTTex); SAMPLER(sampler_LUTTex);
            TEXTURE2D(_StructTex); SAMPLER(sampler_StructTex);

            CBUFFER_START(UnityPerMaterial)
                float4 _LUTTex_ST, _StructTex_ST;
                float4 _P4, _P5, _P6, _P7, _P8, _P9, _P10, _P11, _P12, _P13, _P14, _P15, _P16, _P17, _P18, _P19, _P20, _GatherFrom, _OrbitCenter;
                // card extensions of the extended preset (agent_ext.py points_hlsl_ax): all zero = the base card
                float4 _P21, _P22, _P23, _P24, _P25, _P26, _P27, _P28, _P29, _P30, _P31;
                float4 _F0, _F1, _F2, _F3, _F4, _F5, _F6, _F7, _F8, _F9, _F10, _F11, _F12, _F13, _F14, _F15;
                float _Scatter, _UseTex, _Intensity, _Additive, _SrcBlend, _DstBlend;
            CBUFFER_END

            struct Attributes { float4 positionOS : POSITION; float2 uv : TEXCOORD0; };
            struct Varyings
            {
                float4 positionCS : SV_POSITION;
                float2 uv : TEXCOORD0;
                float3 worldUe : TEXCOORD1;   // card rest position, UE cm (WPT_EXCLUDE_ALL_SHADER_OFFSETS)
            };

            // ---- WPO Custom node, verbatim ----
            float3 PointsWPO(float2 UV0, float3 WorldPos, float3 right, float3 up, float TreeTime)
            {
                float4 P4 = _P4, P5 = _P5, P7 = _P7, P9 = _P9, P10 = _P10, P11 = _P11, P12 = _P12, P13 = _P13, P15 = _P15;
                float3 P16 = _P16.xyz, P17 = _P17.xyz, P18 = _P18.xyz, P19 = _P19.xyz;
                float3 GatherFrom = _GatherFrom.xyz, OrbitCenter = _OrbitCenter.xyz;
                float Scatter = _Scatter;
                float3 P25 = _P25.xyz, P26 = _P26.xyz, P28 = _P28.xyz, P29 = _P29.xyz, P30 = _P30.xyz;
                float3 F0 = _F0.xyz, F1 = _F1.xyz, F2 = _F2.xyz, F3 = _F3.xyz, F4 = _F4.xyz, F5 = _F5.xyz, F6 = _F6.xyz, F7 = _F7.xyz, F8 = _F8.xyz, F9 = _F9.xyz, F10 = _F10.xyz, F11 = _F11.xyz, F12 = _F12.xyz, F13 = _F13.xyz, F14 = _F14.xyz, F15 = _F15.xyz;
                float2 c = UV0 - 0.5;
                float idx = frac(sin(dot(WorldPos * 0.01, float3(12.9898, 78.233, 37.719))) * 43758.5453);
                float Start = P4.x; float Dur = max(P4.y, 1e-3); float Spread = P4.z;
                float Size = P5.x; float Jitter = P5.y; float Settle = P5.z;
                float Rise = P7.x; float Period = max(P7.y, 0.01); float Wander = P7.z;
                float delay = frac(idx * 7.31 + frac(idx * 113.7)) * Spread;
                float t = saturate((TreeTime - Start - delay) / Dur);
                float ease = 1.0 - pow(1.0 - t, 3.0);
                float3 fromOff = GatherFrom - WorldPos;
                float Sc = step(0.5, Scatter);
                float gS = lerp(1.0, saturate(P29.z), step(1e-4, P29.z));   // gather_scatter.strength < 1: only this share of the way
                float3 off = fromOff * lerp(1.0 - ease, ease, Sc) * gS;
                float3 jit = float3(sin(TreeTime * 3.1 + idx * 61.0), sin(TreeTime * 2.7 + idx * 37.0),
                                    sin(TreeTime * 3.7 + idx * 17.0)) * Jitter * (Settle + (1.0 - Settle) * (1.0 - ease));
                float prog = frac(TreeTime / Period + idx);
                float3 rise = float3(sin(idx * 40.0 + TreeTime * 0.8), cos(idx * 23.0 + TreeTime * 0.7), 0.0) * Wander * prog
                            + float3(0.0, 0.0, 1.0) * Rise * prog * Period;
                rise *= step(0.001, abs(Rise));
                float sz = Size * lerp(0.35 + 0.65 * ease, 1.0 - 0.5 * ease, Sc);
                float3 rel = WorldPos - OrbitCenter;
                float Grav = P10.x; float Drag = P10.y; float OrbW = P10.z;
                float Tum = P11.x; float PulseA = P11.y; float GrowFrom = P11.z;
                float Radial = P12.x; float GrowDur = P12.y; float SideSp = P12.z;
                float GrowDelay = P13.x; float GrowTo = P13.y;
                float age = prog * Period;
                float fd = lerp(age, (1.0 - exp(-Drag * age)) / max(Drag, 1e-3), step(1e-4, Drag));
                float h1 = frac(idx * 91.7) - 0.5; float h2 = frac(idx * 57.3) - 0.5;
                float3 v = P9.xyz + float3(h1, h2, 0.0) * 2.0 * SideSp + normalize(rel + float3(1e-3, 0.0, 0.0)) * Radial;
                float3 mv = v * fd + float3(0.0, 0.0, 1.0) * 0.5 * Grav * age * age;
                float ang = OrbW * (TreeTime - P13.z * age);
                float3 orbOff = float3(rel.x * cos(ang) - rel.y * sin(ang) - rel.x, rel.x * sin(ang) + rel.y * cos(ang) - rel.y, 0.0);
                float gk = saturate((TreeTime - GrowDelay) / max(GrowDur, 1e-3));
                float gsc = lerp(1.0, lerp(GrowFrom, GrowTo, gk), step(1e-4, GrowDur));
                float3 growOff = rel * (gsc - 1.0);
                float pmul = 1.0 + PulseA * sin(TreeTime * 6.2831853 / 1.5);
                float ta = (Tum * TreeTime + idx * 6.2831853) * step(1e-4, abs(Tum));
                // PARTICLE_LOOK: per-card random start angle (+ slow spin), size jitter, growth over life; P16.z = content scale
                float RotRand = P16.x; float SizeJit = P16.y; float CScale = max(P16.z, 1e-3);
                float LifeG0 = P17.x; float LifeG1 = P17.y; float RotRate = P17.z;
                ta += (frac(idx * 29.7) - 0.5) * 6.2831853 * RotRand + h1 * 2.0 * RotRate * age;
                float lookS = CScale * (1.0 + SizeJit * (frac(idx * 173.3) * 2.0 - 1.0))
                            * lerp(1.0, lerp(LifeG0, LifeG1, pow(prog, 0.6)), step(0.001, abs(Rise)));
                // PARTICLE_SYSTEM: respawn point per life cycle (P18), shared curl-ish flow field (P19.xy), taper (P19.z)
                float lifeOn = step(0.001, abs(Rise));
                float cyc = floor(TreeTime / Period + idx);
                float3 hj = frac(sin(float3(idx * 127.1 + cyc * 311.7, idx * 269.5 + cyc * 183.3, idx * 419.2 + cyc * 371.9)) * 43758.5453) * 2.0 - 1.0;
                float3 spawnJ = hj * P18 * lifeOn;
                float3 fpos = (WorldPos + spawnJ) * P19.y;
                float3 flow = float3(sin(fpos.z * 1.7 + fpos.y + TreeTime * 0.9), cos(fpos.x * 1.3 + fpos.z * 0.6 + TreeTime * 0.7),
                                     0.35 * sin(fpos.y * 1.1 + fpos.x * 0.8 + TreeTime * 1.1)) * P19.x * min(age, 1.2) * lifeOn;
                float2 relh = (WorldPos.xy + spawnJ.xy) - OrbitCenter.xy;
                float3 taper = float3(-relh * P19.z * saturate(prog), 0.0) * lifeOn;
                float2 c2 = float2(c.x * cos(ta) - c.y * sin(ta), c.x * sin(ta) + c.y * cos(ta));
                float3 velW = v + float3(0.0, 0.0, Rise * step(0.001, abs(Rise)) + Grav * age);
                float3 fwdV = normalize(cross(right, up));
                float3 velS = velW - dot(velW, fwdV) * fwdV;
                float spd = length(velS);
                float velOn = step(0.5, P15.x) * step(1.0, spd);
                float3 ax = lerp(up, velS / max(spd, 1e-3), velOn);
                float3 px = lerp(right, normalize(cross(fwdV, ax)), velOn);
                float strL = 1.0 + velOn * P15.y * spd * 0.01;
                // projectile_arc (P25 start, UE cm; P26 = seconds, arc height cm, per-card stagger s): the cards fly from the start to
                // the element along a parabola, staggered into a trail
                float arcOn = step(1e-4, P26.x);
                float fa = saturate((TreeTime - P4.x - frac(idx * 3.7) * P26.z) / max(P26.x, 1e-3));
                float3 arcOff = arcOn * ((P25 - OrbitCenter) * (1.0 - fa) + float3(0.0, 0.0, 1.0) * P26.y * 4.0 * fa * (1.0 - fa));
                // flow_along_spline (P28 = on, path lengths per second, once; P29 = start s, per-card stagger s; F0..F15 = the path as
                // 16 points at equal arc length, UE cm). Each card is projected on the path and moves on from there; a looping
                // card shrinks at both ends, a one-shot card is put away at the end.
                float3 spP[16] = {F0, F1, F2, F3, F4, F5, F6, F7, F8, F9, F10, F11, F12, F13, F14, F15};
                float spOn = step(0.5, P28.x);
                float spBd = 1e20; float spU0 = 0.0; float3 spQ0 = WorldPos;
                for (int spk = 0; spk < 15; spk++) {
                    float3 spA = spP[spk]; float3 spAB = spP[spk + 1] - spA;
                    float spH = saturate(dot(WorldPos - spA, spAB) / max(dot(spAB, spAB), 1e-4));
                    float3 spQ = spA + spAB * spH;
                    float spD = dot(WorldPos - spQ, WorldPos - spQ);
                    if (spD < spBd) { spBd = spD; spU0 = (spk + spH) / 15.0; spQ0 = spQ; }
                }
                float spU = spU0 + P28.y * max(TreeTime - P29.x - frac(idx * 5.3) * P29.y, 0.0);
                // body_length (P30 = share of the path, head start): the cards line up along a body by idx, the body moves as one
                float bodyOn = step(1e-4, P30.x);
                spU = lerp(spU, P30.y + P28.y * max(TreeTime - P29.x, 0.0) - idx * P30.x, bodyOn);
                float spUw = lerp(lerp(frac(spU), min(spU, 1.0), step(0.5, P28.z)), saturate(spU), bodyOn);
                float spS = spUw * 15.0; float spI = clamp(floor(spS), 0.0, 14.0);
                float3 spPos = lerp(spP[(int)spI], spP[(int)spI + 1], saturate(spS - spI));
                float3 spOff = spOn * (spPos - spQ0);
                float spFade = lerp(smoothstep(0.0, 0.04, spUw) * (1.0 - smoothstep(0.96, 1.0, spUw)), step(spU, 1.0), step(0.5, P28.z));
                spFade = lerp(spFade, step(0.0, spU) * step(spU, 1.0), bodyOn);
                sz *= lerp(1.0, spFade, spOn);
                return arcOff + spOff + off + jit + rise + mv + orbOff + growOff + spawnJ + flow + taper + (px * c2.x + ax * c2.y * strL) * sz * pmul * gsc * lookS;
            }

            Varyings vert(Attributes v)
            {
                Varyings o;
                float3 wsUnity = TransformObjectToWorld(v.positionOS.xyz);
                float3 W = UnityToUeCm(wsUnity);
                // ResolvedView.ViewRight / ViewUp in UE world space
                float3 right = UnityDirToUe(UNITY_MATRIX_V[0].xyz);
                float3 up = UnityDirToUe(UNITY_MATRIX_V[1].xyz);
                float3 offUe = PointsWPO(v.uv, W, right, up, _TreeTime);
                o.positionCS = TransformWorldToHClip(wsUnity + UeCmToUnity(offUe));
                o.uv = v.uv;
                o.worldUe = W;
                return o;
            }

            // ---- pixel Custom node, verbatim ----
            half4 frag(Varyings i) : SV_Target
            {
                float TreeTime = _TreeTime;
                float2 UV0 = i.uv; float3 WorldPos = i.worldUe;
                float4 P4 = _P4, P6 = _P6, P7 = _P7, P8 = _P8, P14 = _P14;
                float3 P21 = _P21.xyz, P22 = _P22.xyz, P23 = _P23.xyz, P24 = _P24.xyz, P27 = _P27.xyz, P31 = _P31.xyz;
                float Scatter = _Scatter, UseTex = _UseTex;
                float idx = frac(sin(dot(WorldPos * 0.01, float3(12.9898, 78.233, 37.719))) * 43758.5453);
                float h = saturate((WorldPos.z - P6.y) / max(P6.z, 1.0));
                float Start = P4.x; float Dur = max(P4.y, 1e-3); float Spread = P4.z;
                float delay = frac(idx * 7.31 + frac(idx * 113.7)) * Spread;
                float t = saturate((TreeTime - Start - delay) / Dur);
                float ease = 1.0 - pow(1.0 - t, 3.0);
                float r = length(UV0 - 0.5);
                float disc = 1.0 - smoothstep(0.30, 0.5, r);
                float fadeBottom = smoothstep(0.0, P6.x, h);
                float FbCols = max(P8.x, 1.0); float FbRows = max(P8.y, 1.0); float FbFps = P8.z;
                float fbN = FbCols * FbRows;
                float pulse = 0.85 + 0.15 * sin(TreeTime * 4.0 + idx * 12.0);
                float Rise = P7.x; float Period = max(P7.y, 0.01);
                float prog = frac(TreeTime / Period + idx);
                float rising = step(0.001, abs(Rise));
                float life = lerp(1.0, smoothstep(0.0, 0.12, prog) * (1.0 - smoothstep(0.55, 1.0, prog)), rising);
                float fbOnce = step(FbFps, -0.001);
                float fbT = max(TreeTime - Start, 0.0) * abs(FbFps) / fbN + idx * (1.0 - fbOnce);
                float fbLin = max(TreeTime - Start, 0.0) * abs(FbFps) / fbN;
                float fbF = floor(lerp(lerp(frac(fbT), prog, rising), saturate(fbLin), fbOnce) * fbN);
                fbF = min(fbF, fbN - 1.0);
                float fbAlive = lerp(1.0, 1.0 - step(1.0, fbLin), fbOnce);
                float2 fbCell = float2(fmod(fbF, FbCols), floor(fbF / FbCols));
                float2 uvA = saturate(UV0);
                // uv_scroll (P21.xy, UV per second; not on atlases) and distortion (P21.z)
                float scrollOn = step(1e-4, abs(P21.x) + abs(P21.y)) * step(FbCols * FbRows, 1.5);
                uvA = lerp(uvA, frac(uvA + float2(P21.x, P21.y) * TreeTime), scrollOn);
                uvA = saturate(uvA + P21.z * 0.12 * float2(sin(UV0.y * 17.0 + TreeTime * 3.1 + idx * 9.0), cos(UV0.x * 13.0 + TreeTime * 2.3 + idx * 5.0)));
                float2 fbUV = (uvA + fbCell) / float2(FbCols, FbRows);
                float texA = SAMPLE_TEXTURE2D(_StructTex, sampler_StructTex, fbUV).r;
                float useT = saturate(UseTex);
                float edgeFix = step(1.5, UseTex);
                float vig = 1.0 - smoothstep(max(0.28 - _P20.y, 0.0), 0.5, r);   // CARD_MELT edge inset
                float shape = lerp(disc, texA * lerp(1.0, vig, edgeFix), useT);
                float lutU = lerp(h, prog, rising);
                float3 col = SAMPLE_TEXTURE2D(_LUTTex, sampler_LUTTex, float2(lutU, 0.5)).rgb;
                float Sc = step(0.5, Scatter);
                float a = shape * lerp(ease, 1.0 - 0.9 * ease, Sc) * fadeBottom * life * lerp(1.0, fbAlive, useT);
                float CM = P14.x; float Tot = max(P14.y, 1e-3);
                float tc = saturate((TreeTime - P4.x) / Tot);
                float inW = step(0.0, TreeTime - P4.x) * step(TreeTime - P4.x, Tot);
                float eE = smoothstep(0.0, 0.10, tc) * (1.0 - smoothstep(0.80, 1.0, tc));
                float cf = 1.0;
                cf = lerp(cf, inW * (1.0 - smoothstep(0.97, 1.0, tc)), step(0.5, CM) * step(CM, 1.5));
                cf = lerp(cf, tc * inW * (1.0 - smoothstep(0.94, 1.0, tc)), step(1.5, CM) * step(CM, 2.5));
                cf = lerp(cf, (1.0 - tc) * smoothstep(0.0, 0.03, tc), step(2.5, CM) * step(CM, 3.5));
                cf = lerp(cf, tc * tc * inW * (1.0 - smoothstep(0.94, 1.0, tc)), step(3.5, CM) * step(CM, 4.5));
                cf = lerp(cf, eE * (0.3 + 0.7 * (0.5 + 0.5 * sin(TreeTime * 6.2831853 * 2.0))), step(4.5, CM) * step(CM, 5.5));
                cf = lerp(cf, eE * lerp(0.2, 1.0, step(0.4, frac(floor(TreeTime * 12.0) * 0.61803398875 + 0.17))), step(5.5, CM));
                // CARD_ENV_END: P14.z = 1 lets ease_out (CM 0) cards fade out at the end of their envelope
                cf = lerp(cf, step(0.0, TreeTime - P4.x) * (1.0 - smoothstep(0.85, 1.0, tc)), step(CM, 0.5) * step(0.5, P14.z));
                a *= cf * _P20.x;                                              // CARD_MELT single-card opacity
                // flicker (P22.x per second, P22.y amount), dissolve (P22.z), reveal (P23.y: 1 appear, 2 dissipate; P23.z seconds)
                float flk = frac(sin(floor(TreeTime * max(P22.x, 0.01) + idx * 7.0) * 12.9898 + idx * 78.233) * 43758.5453);
                a *= lerp(1.0, step(0.35, flk) * (0.6 + 0.4 * flk), saturate(P22.y));
                float2 nq = UV0 * 6.0 + idx * 17.0; float2 ni = floor(nq); float2 nf = frac(nq); nf = nf * nf * (3.0 - 2.0 * nf);
                float n00 = frac(sin(dot(ni, float2(127.1, 311.7))) * 43758.5453);
                float n10 = frac(sin(dot(ni + float2(1.0, 0.0), float2(127.1, 311.7))) * 43758.5453);
                float n01 = frac(sin(dot(ni + float2(0.0, 1.0), float2(127.1, 311.7))) * 43758.5453);
                float n11 = frac(sin(dot(ni + float2(1.0, 1.0), float2(127.1, 311.7))) * 43758.5453);
                float nz = lerp(lerp(n00, n10, nf.x), lerp(n01, n11, nf.x), nf.y);
                float lifeT = lerp(saturate((TreeTime - P4.x) / Tot), prog, rising);
                float ero = saturate(P22.z) * lifeT;
                a *= lerp(1.0, smoothstep(ero, ero + 0.08, nz), step(1e-4, P22.z));
                float rvT = saturate((TreeTime - P4.x) / max(P23.z, 1e-3));
                a *= lerp(1.0, smoothstep(1.0 - rvT, 1.0 - rvT + 0.1, nz), step(0.5, P23.y) * step(P23.y, 1.5));
                float rvD = saturate((TreeTime - P4.x - P24.z) / max(P23.z, 1e-3));   // dissipating starts P24.z seconds in
                a *= lerp(1.0, 1.0 - smoothstep(1.0 - rvD, 1.0 - rvD + 0.1, nz), step(1.5, P23.y));
                // polar_sweep (P27 = mode 1 angular / 2 radial / 3 rotating, seconds or turns per second, amount)
                float pAng = atan2(UV0.y - 0.5, UV0.x - 0.5) / 6.2831853 + 0.5;
                float pT = saturate((TreeTime - P4.x) / max(P27.y, 1e-3));
                float pm = P27.x;
                a *= lerp(1.0, 1.0 - smoothstep(pT, pT + 0.04, pAng), step(0.5, pm) * step(pm, 1.5));
                a *= lerp(1.0, 1.0 - smoothstep(pT, pT + 0.08, r * 2.0), step(1.5, pm) * step(pm, 2.5));
                a *= lerp(1.0, lerp(1.0, 0.25 + 0.75 * frac(pAng - TreeTime * P27.y), saturate(P27.z)), step(2.5, pm));
                // PARTICLE_LOOK: smoke / fire cards (P16.x > 0) get flattened interior shading
                col *= lerp(1.0, lerp(0.35 + 0.65 * texA, 0.72 + 0.28 * texA, step(0.001, _P16.x)), edgeFix);
                // posterize (P23.x steps, from 2), rim (P24.x gain, P24.y power: by distance from the card centre, a card has no
                // normal), approximate lighting (P31.x on, P31.y ambient share: brighter at the top)
                col = lerp(col, floor(col * max(P23.x, 2.0) + 0.5) / max(P23.x, 2.0), step(1.5, P23.x));
                col += col * P24.x * pow(saturate(r * 2.0), max(P24.y, 0.5));
                col *= lerp(1.0, P31.y + (1.0 - P31.y) * (1.0 - uvA.y), P31.x);
                float3 emissive = col * pulse * _Intensity;
                float opacity = saturate(a) * UeSoftFade(i.positionCS);
                if (_Additive > 0.5) return half4(emissive * opacity, 0);
                return half4(emissive, opacity);
            }
            ENDHLSL
        }
    }
}
