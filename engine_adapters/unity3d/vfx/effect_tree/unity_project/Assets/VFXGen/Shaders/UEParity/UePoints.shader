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

            TEXTURE2D(_LUTTex); SAMPLER(sampler_LUTTex);
            TEXTURE2D(_StructTex); SAMPLER(sampler_StructTex);

            CBUFFER_START(UnityPerMaterial)
                float4 _LUTTex_ST, _StructTex_ST;
                float4 _P4, _P5, _P6, _P7, _P8, _P9, _P10, _P11, _P12, _P13, _P14, _P15, _P16, _P17, _P18, _P19, _P20, _GatherFrom, _OrbitCenter;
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
                float3 off = fromOff * lerp(1.0 - ease, ease, Sc);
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
                // PARTICLE_LOOK(09-29): per-card random start angle (+ slow spin), size jitter, growth over life; P16.z = content scale
                float RotRand = P16.x; float SizeJit = P16.y; float CScale = max(P16.z, 1e-3);
                float LifeG0 = P17.x; float LifeG1 = P17.y; float RotRate = P17.z;
                ta += (frac(idx * 29.7) - 0.5) * 6.2831853 * RotRand + h1 * 2.0 * RotRate * age;
                float lookS = CScale * (1.0 + SizeJit * (frac(idx * 173.3) * 2.0 - 1.0))
                            * lerp(1.0, lerp(LifeG0, LifeG1, pow(prog, 0.6)), step(0.001, abs(Rise)));
                // PARTICLE_SYSTEM(09-30): respawn point per life cycle (P18), shared curl-ish flow field (P19.xy), taper (P19.z)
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
                return off + jit + rise + mv + orbOff + growOff + spawnJ + flow + taper + (px * c2.x + ax * c2.y * strL) * sz * pmul * gsc * lookS;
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
                float2 fbUV = (saturate(UV0) + fbCell) / float2(FbCols, FbRows);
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
                // CARD_ENV_END(10-01): P14.z = 1 lets ease_out (CM 0) cards fade out at the end of their envelope
                cf = lerp(cf, step(0.0, TreeTime - P4.x) * (1.0 - smoothstep(0.85, 1.0, tc)), step(CM, 0.5) * step(0.5, P14.z));
                a *= cf * _P20.x;                                              // CARD_MELT single-card opacity
                // PARTICLE_LOOK(09-30): smoke / fire cards (P16.x > 0) get flattened interior shading
                col *= lerp(1.0, lerp(0.35 + 0.65 * texA, 0.72 + 0.28 * texA, step(0.001, _P16.x)), edgeFix);
                float3 emissive = col * pulse * _Intensity;
                float opacity = saturate(a);
                if (_Additive > 0.5) return half4(emissive * opacity, 0);
                return half4(emissive, opacity);
            }
            ENDHLSL
        }
    }
}
