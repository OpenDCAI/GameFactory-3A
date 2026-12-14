// Port of the UE master material M_VFX_Tree_{additive,alpha,lit} built by
// executor_ue/engine/ue_render/tree_compile_b.py. The Custom-node HLSL is carried
// over line for line (TreeField below); the graph around it is reproduced in the fragment:
//   Emissive = rgb * Intensity + Fresnel * FresnelGain * gate * LUT(0.9)
//   Opacity  = (a + 0.6 * Fresnel * FresnelGain * gate) * lerp(1, 1 - |VertexNormalWS.z|, CapKill)
// UE BLEND_ADDITIVE writes Emissive * Opacity with One/One; BLEND_TRANSLUCENT is SrcAlpha /
// InvSrcAlpha; the lit master puts rgb in BaseColor and 0.15 x Emissive in Emissive.
// Time is the global _TreeTime (the MPC_Tree.TreeTime clock), never _Time.
Shader "VFXGen/UEParity/TreeMaster"
{
    Properties
    {
        _StructTex("StructTex", 2D) = "white" {}
        _NoiseTex("NoiseTex", 2D) = "gray" {}
        _LUTTex("LUTTex", 2D) = "white" {}
        _P0("P0 ScrollU ScrollV Distort", Vector) = (0.15, -0.35, 0.08, 0)
        _P1("P1 Steps EroAmt EroSmooth", Vector) = (0, 0.12, 0.3, 0)
        _P2("P2 Polar NzTile LutShift", Vector) = (0, 3, 0.02, 0)
        _P3("P3 HeightPow HeatGain AlphaGain", Vector) = (0.35, 1.5, 1.8, 0)
        _P4("P4 Start Dur RevealMode", Vector) = (0, 3, 0, 0)
        _P5("P5 Total FadeOut FlickerHz", Vector) = (0, 0, 0, 0)
        _P6("P6 FbCols FbRows FbFps", Vector) = (0, 0, 0, 0)
        _P7("P7 CurveMode DiscEdge", Vector) = (0, 0, 0, 0)
        _P8("P8 SweepMode SweepTime SweepAmount", Vector) = (0, 0, 0, 0)
        _P9("P9 TileU TileV OffsetU", Vector) = (1, 1, 0, 0)
        _P10("P10 OffsetV ReverseU", Vector) = (0, 0, 0, 0)
        _Intensity("Intensity", Float) = 5
        _FresnelExp("FresnelExp", Float) = 3
        _FresnelGain("FresnelGain", Float) = 0
        _CapKill("CapKill", Float) = 0
        _FresnelMask("FresnelMask", Float) = 0
        _TexColor("TexColor", Float) = 0
        _Lit("Lit master", Float) = 0
        _Additive("Additive master", Float) = 1
        _Opaque("Opaque (masked) master", Float) = 0
        _SolidLit("SolidLit", Float) = 0
        _CutoutOn("Sphere cutout", Float) = 0
        _CutoutCenter("CutoutCenter (UE cm)", Vector) = (0, 0, 0, 0)
        _CutoutRadius("CutoutRadius (cm)", Float) = 0
        _CutoutSoftness("CutoutSoftness (cm)", Float) = 1
        _SrcBlend("SrcBlend", Float) = 1
        _DstBlend("DstBlend", Float) = 1
        _ZWrite("ZWrite", Float) = 0
    }
    SubShader
    {
        Tags { "RenderType" = "Transparent" "Queue" = "Transparent" "RenderPipeline" = "UniversalPipeline" "IgnoreProjector" = "True" }
        HLSLINCLUDE
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl"
            #include "UeParityCommon.hlsl"

            TEXTURE2D(_StructTex); SAMPLER(sampler_StructTex);
            TEXTURE2D(_NoiseTex); SAMPLER(sampler_NoiseTex);
            TEXTURE2D(_LUTTex); SAMPLER(sampler_LUTTex);

            CBUFFER_START(UnityPerMaterial)
                float4 _StructTex_ST, _NoiseTex_ST, _LUTTex_ST;
                float4 _P0, _P1, _P2, _P3, _P4, _P5, _P6, _P7, _P8, _P9, _P10;
                float _FresnelMask;
                float _Intensity, _FresnelExp, _FresnelGain, _CapKill, _TexColor, _Lit, _Additive, _Opaque, _SolidLit;
                float _SrcBlend, _DstBlend, _ZWrite;
                float _CutoutOn, _CutoutRadius, _CutoutSoftness; float4 _CutoutCenter;
            CBUFFER_END

            // ---- UE Custom node (HLSL constant), verbatim apart from the sampling macros ----
            float4 TreeField(float2 UV, float TreeTime, float4 P0, float4 P1, float4 P2, float4 P3, float4 P4,
                             float4 P5, float4 P6, float4 P7, float TexColor)
            {
                float ScrollU = P0.x; float ScrollV = P0.y; float Distort = P0.z;
                float Steps   = P1.x; float EroAmt  = P1.y; float EroSmooth = P1.z;
                float Polar   = P2.x; float NzTile  = P2.y; float LutShift  = P2.z;
                float HeightPow = P3.x; float HeatGain = P3.y; float AlphaGain = P3.z;
                float Start = P4.x; float Dur = max(P4.y, 1e-3); float RevealMode = P4.z;
                float Total = max(P5.x, Dur); float FadeOut = P5.y;
                float FbCols = P6.x; float FbRows = P6.y; float FbFps = P6.z;
                float t = saturate((TreeTime - Start) / Dur);
                float env = smoothstep(0.0, 0.10, t) * (1.0 - smoothstep(0.80, 1.0, t));
                float CurveMode = P7.x;
                float DiscEdge = P7.y;
                float inWin = step(0.0, TreeTime - Start) * step(TreeTime - Start, Dur);
                float envC = inWin * (1.0 - smoothstep(0.97, 1.0, t));
                float envU = t * inWin * (1.0 - smoothstep(0.94, 1.0, t));
                float envD = (1.0 - t) * smoothstep(0.0, 0.03, t);
                float envI = t * t * inWin * (1.0 - smoothstep(0.94, 1.0, t));
                float envP = env * (0.3 + 0.7 * (0.5 + 0.5 * sin(TreeTime * 6.2831853 * 2.0)));
                float envF = env * lerp(0.2, 1.0, step(0.4, frac(floor(TreeTime * 12.0) * 0.61803398875 + 0.17)));
                env = lerp(env, envC, step(0.5, CurveMode) * step(CurveMode, 1.5));
                env = lerp(env, envU, step(1.5, CurveMode) * step(CurveMode, 2.5));
                env = lerp(env, envD, step(2.5, CurveMode) * step(CurveMode, 3.5));
                env = lerp(env, envI, step(3.5, CurveMode) * step(CurveMode, 4.5));
                env = lerp(env, envP, step(4.5, CurveMode) * step(CurveMode, 5.5));
                env = lerp(env, envF, step(5.5, CurveMode));

                // extended preset: texture tiling / offset and reversed U (P9, P10); the defaults leave UV unchanged
                float2 uv = UV * float2(_P9.x, _P9.y) + float2(_P9.z, _P10.x); uv.x = lerp(uv.x, 1.0 - uv.x, _P10.y);
                float2 cuv = uv - 0.5;
                float2 pol = float2(saturate(length(cuv) * 2.0), frac(0.5 + atan2(cuv.y, cuv.x) / 6.2831853));
                float2 buv = lerp(uv, pol, Polar);
                float v = buv.y;
                float2 suv = buv + float2(ScrollU, ScrollV) * TreeTime;
                float2 nuv = buv * NzTile + float2(0.13, -0.07) * TreeTime;
                float2 nz2 = SAMPLE_TEXTURE2D(_NoiseTex, sampler_NoiseTex, nuv).rg;
                float2 d = (nz2 * 2.0 - 1.0) * Distort;
                float nzR = SAMPLE_TEXTURE2D(_NoiseTex, sampler_NoiseTex, uv * NzTile).r;
                float4 st4 = SAMPLE_TEXTURE2D(_StructTex, sampler_StructTex, suv + d);
                float g = st4.r;
                float fbOn = step(0.5, FbCols);
                float fbN = max(FbCols * FbRows, 1.0);
                float fbT = max(TreeTime - Start, 0.0) * abs(FbFps);
                float fbF = lerp(floor(frac(fbT / fbN) * fbN), min(floor(fbT), fbN - 1.0), step(FbFps, -0.001));
                float2 fbCell = float2(fmod(fbF, max(FbCols, 1.0)), floor(fbF / max(FbCols, 1.0)));
                float2 fbUV = (saturate(uv + d) + fbCell) / float2(max(FbCols, 1.0), max(FbRows, 1.0));
                float4 fb4 = SAMPLE_TEXTURE2D(_StructTex, sampler_StructTex, fbUV);
                g = lerp(g, fb4.r, fbOn);
                st4 = lerp(st4, fb4, fbOn);
                g = lerp(g, st4.a * (0.15 + 0.85 * nzR), TexColor);

                float hm_cart = UePow(saturate(1.0 - v), HeightPow);
                // UE's pow(0, 0) is not a number there: with a tiled or offset v nothing is drawn from v = 1 on
                hm_cart *= (abs(_P9.y - 1.0) + abs(_P10.x) > 0.0 && v >= 1.0) ? 0.0 : 1.0;
                float hm_ring = 1.0 - saturate(abs(pol.x - 0.70) / 0.30);
                float hm = lerp(hm_cart, hm_ring, Polar);
                float field = g * hm;
                float q = floor(field * max(Steps, 1.0)) / max(Steps, 1.0);
                field = lerp(field, q, step(1.0, Steps));

                float ero = EroAmt;
                ero = lerp(ero, lerp(1.0, EroAmt, t), step(0.5, RevealMode) * step(RevealMode, 1.5));
                ero = lerp(ero, lerp(EroAmt, 1.0, t), step(1.5, RevealMode) * step(RevealMode, 2.5));
                ero = lerp(ero, lerp(EroAmt, 1.0, t * t), step(4.5, RevealMode));
                float alpha = saturate((field - ero) / max(EroSmooth, 1e-4)) * AlphaGain;
                if (_Opaque > 0.5) alpha = step(ero, field) * (1.0 - step(1.0, ero)) * AlphaGain;
                alpha *= lerp(env, 1.0, step(0.5, RevealMode));
                alpha *= lerp(1.0, UePow(saturate(1.0 - t), 1.35), step(4.5, RevealMode));
                float isSheet = step(3.5, RevealMode) * (1.0 - step(4.5, RevealMode));
                float isStream = step(2.5, RevealMode) * (1.0 - isSheet);
                float head = t * 1.15;
                alpha *= lerp(1.0, (1.0 - smoothstep(head - 0.08, head, buv.x)) * (1.0 - UePow(abs(buv.y * 2.0 - 1.0), 2.0)), isStream);
                float head4 = t + 0.02;
                alpha *= lerp(1.0, (1.0 - smoothstep(head4 - 0.02, head4, buv.x)) * (1.0 - UePow(abs(buv.y * 2.0 - 1.0), 18.0)), isSheet);
                float lutU = lerp(saturate(field * HeatGain + LutShift), buv.x, isStream);
                float tt = TreeTime - Start;
                float tail = 1.0 - smoothstep(Total - max(FadeOut, 1e-3), Total, tt) * step(0.01, FadeOut);
                alpha *= lerp(1.0, tail, step(0.5, RevealMode));
                float FlickerHz = P5.z;
                float fk = floor(TreeTime * FlickerHz) + LutShift * 29.0;
                float strobe = step(0.45, frac(fk * 0.61803398875));
                alpha *= lerp(1.0, strobe, step(0.01, FlickerHz));
                alpha *= lerp(1.0, 1.0 - smoothstep(0.40, 0.50, length(cuv)), step(0.5, DiscEdge));
                // extended preset: polar sweep in time (P8 = mode 1 angular / 2 radial / 3 rotating, seconds or turns per second, amount)
                float swM = _P8.x;
                float swT = saturate((TreeTime - Start) / max(_P8.y, 1e-3));
                alpha *= lerp(1.0, 1.0 - smoothstep(swT * 1.04 - 0.04, swT * 1.04, pol.y), step(0.5, swM) * step(swM, 1.5));
                alpha *= lerp(1.0, 1.0 - smoothstep(swT * 1.08 - 0.08, swT * 1.08, pol.x), step(1.5, swM) * step(swM, 2.5));
                alpha *= lerp(1.0, lerp(1.0, 0.25 + 0.75 * frac(pol.y - TreeTime * _P8.y), saturate(_P8.z)), step(2.5, swM));
                float3 col = SAMPLE_TEXTURE2D(_LUTTex, sampler_LUTTex, float2(lutU, 0.5)).rgb;
                col = lerp(col, st4.rgb, TexColor);
                float edgeW = max(EroSmooth, 1e-4) * 2.0;
                float edge = TexColor * step(0.5, RevealMode) * saturate(1.0 - abs(field - ero) / edgeW) * step(0.02, ero);
                float3 edgeCol = SAMPLE_TEXTURE2D(_LUTTex, sampler_LUTTex, float2(0.95, 0.5)).rgb * 3.0;
                col = lerp(col, edgeCol, edge);
                if (_Opaque < 0.5) alpha = max(alpha, edge * 0.9 * step(0.5, RevealMode) * TexColor);
                if (_Opaque > 0.5) alpha *= step(Start + 1e-6, TreeTime) * (1.0 - step(Start + Total, TreeTime));
                return float4(col, saturate(alpha));
            }

        ENDHLSL

        Pass
        {
            Name "UEForward"
            Tags { "LightMode" = "UniversalForward" }
            Blend [_SrcBlend] [_DstBlend]
            ZWrite [_ZWrite]
            Cull Off

            HLSLPROGRAM
            #pragma vertex vert
            #pragma fragment frag
            #pragma target 4.5
            #pragma multi_compile _ _MAIN_LIGHT_SHADOWS _MAIN_LIGHT_SHADOWS_CASCADE
            #pragma multi_compile _ _ADDITIONAL_LIGHTS
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Lighting.hlsl"
            #include "UeParityLighting.hlsl"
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
            struct Attributes { float4 positionOS : POSITION; float3 normalOS : NORMAL; float2 uv : TEXCOORD0; };
            struct Varyings
            {
                float4 positionCS : SV_POSITION;
                float2 uv : TEXCOORD0;
                float3 normalWS : TEXCOORD1;
                float3 positionWS : TEXCOORD2;
            };

            Varyings vert(Attributes v)
            {
                Varyings o;
                VertexPositionInputs p = GetVertexPositionInputs(v.positionOS.xyz);
                o.positionCS = p.positionCS;
                o.positionWS = p.positionWS;
                o.normalWS = TransformObjectToWorldNormal(v.normalOS, false);   // zero normals stay zero
                o.uv = v.uv;
                return o;
            }

            half4 frag(Varyings i, bool front : SV_IsFrontFace) : SV_Target
            {
                float T = _TreeTime;
                float4 c = TreeField(i.uv, T, _P0, _P1, _P2, _P3, _P4, _P5, _P6, _P7, _TexColor);
                // gate: the Fresnel rim follows the clock too
                float tg = saturate((T - _P4.x) / max(_P4.y, 1e-3));
                float envg = smoothstep(0.0, 0.10, tg) * (1.0 - smoothstep(0.80, 1.0, tg));
                float gate = lerp(envg, step(0.001, tg), step(0.5, _P4.z));
                // UE's procedural meshes carry zero normals: PixelNormalWS = normalize(0) is NaN and the Fresnel
                // node's max(0, N.V) drops it (Fresnel = 1 everywhere); VertexNormalWS stays 0 (CapKill inert)
                float n2 = dot(i.normalWS, i.normalWS);
                bool zeroN = n2 < 1e-12;
                float3 nV = zeroN ? float3(0, 0, 0) : i.normalWS * rsqrt(n2);
                float3 N = (front || _UeFresnelFlip < 0.5) ? nV : -nV;
                float3 V = normalize(GetWorldSpaceViewDir(i.positionWS));
                float fres = zeroN ? 1.0 : UeFresnel(N, V, _FresnelExp);
                float fm = fres * _FresnelGain * gate;
                float3 lut9 = SAMPLE_TEXTURE2D(_LUTTex, sampler_LUTTex, float2(0.9, 0.5)).rgb;
                // FRESNEL_MASK (*_fm masters): the rim light only inside the field mask
                float fmask = lerp(1.0, c.a, step(0.5, _FresnelMask));
                float3 emissive = c.rgb * _Intensity + fm * lut9 * fmask;
                // VertexNormalWS.z in UE = world up = Unity y
                float capk = lerp(1.0, 1.0 - abs(nV.y), _CapKill);
                float opacity = (_Opaque > 0.5 ? c.a : (c.a + fm * 0.6 * fmask)) * capk;
                // spatial_cutout master: world-space spherical hole shared by every card (UE cm)
                if (_CutoutOn > 0.5)
                    opacity *= smoothstep(_CutoutRadius, _CutoutRadius + max(_CutoutSoftness, 0.001),
                                          length(UnityToUeCm(i.positionWS) - _CutoutCenter.xyz));
                if (_Opaque > 0.5)
                {
                    clip(opacity - 0.5);
                    float3 litC = UeTranslucentLighting(i.positionWS) * c.rgb * _SolidLit;
                    return half4(litC + emissive * lerp(1.0, 0.15, _SolidLit), 1);
                }
                opacity = saturate(opacity) * UeSoftFade(i.positionCS);
                if (_UeDebug > 1.5) return half4(fres, c.r, front ? 1 : 0, 1);   // calibration: Fresnel, field, facing
                if (_UeDebug > 0.5) return half4(c.a, capk, nV.y * 0.5 + 0.5, 1);
                if (_Lit > 0.5)
                {
                    float3 lit = UeTranslucentLighting(i.positionWS) * c.rgb + emissive * 0.15;
                    return half4(lit, opacity);
                }
                if (_Additive > 0.5) return half4(emissive * opacity, 0);
                return half4(emissive, opacity);
            }
            ENDHLSL
        }

        Pass
        {
            Name "ShadowCaster"
            Tags { "LightMode" = "ShadowCaster" }
            ZWrite On ZTest LEqual ColorMask 0 Cull Off
            HLSLPROGRAM
            #pragma vertex sv
            #pragma fragment sf
            #pragma target 4.5
            #include "Packages/com.unity.render-pipelines.core/ShaderLibrary/CommonMaterial.hlsl"
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Shadows.hlsl"
            float3 _LightDirection;
            struct SA { float4 positionOS : POSITION; float3 normalOS : NORMAL; float2 uv : TEXCOORD0; };
            struct SV { float4 positionCS : SV_POSITION; float2 uv : TEXCOORD0; };
            SV sv(SA v)
            {
                SV o;
                float3 ws = TransformObjectToWorld(v.positionOS.xyz);
                float3 nw = TransformObjectToWorldNormal(v.normalOS, false);
                float l2 = dot(nw, nw);
                nw = l2 > 1e-12 ? nw * rsqrt(l2) : float3(0, 0, 0);   // zero-normal meshes: depth bias only
                o.positionCS = TransformWorldToHClip(ApplyShadowBias(ws, nw, _LightDirection));
                #if UNITY_REVERSED_Z
                o.positionCS.z = min(o.positionCS.z, UNITY_NEAR_CLIP_VALUE);
                #else
                o.positionCS.z = max(o.positionCS.z, UNITY_NEAR_CLIP_VALUE);
                #endif
                o.uv = v.uv;
                return o;
            }
            half4 sf(SV i) : SV_Target
            {
                // only the masked (opaque) master casts: translucent UE materials do not write shadow depth
                clip(_Opaque - 0.5);
                float4 c = TreeField(i.uv, _TreeTime, _P0, _P1, _P2, _P3, _P4, _P5, _P6, _P7, _TexColor);
                clip(c.a - 0.5);
                return 0;
            }
            ENDHLSL
        }
    }
}
