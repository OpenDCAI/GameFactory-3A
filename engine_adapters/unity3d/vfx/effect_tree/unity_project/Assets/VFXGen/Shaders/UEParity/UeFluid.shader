// Port of the UE ground-fluid VAT master M_VFX_FluidVat (built by the UE data pipeline, shipped in the UE project):
// masked DefaultLit, one-shot playback on the tree clock (two-frame lerp of a 64-frame field atlas), every
// Custom node verbatim (UeFluidNodes.hlsl, generated). The UE mesh carries zero normals, so the material
// computes its own normal in local space (tangent_space_normal = false) — mirrored here.
// Lighting = UE DefaultLit in Unity light units: Lambert + GGX (D_GGX, Vis_SmithJointApprox, F_Schlick) from
// the sun, SkyLight diffuse from the calibrated ambient probe, SkyLight specular (EnvBRDFApprox) scaled by the
// same calibrated factor as the goo VAT (stage_calib vat_sky_spec). Opacity-mask clip 1/3 (UE default).
Shader "VFXGen/UEParity/Fluid"
{
    Properties
    {
        Field("Field atlas (R h, G T, BA vel)", 2D) = "black" {}
        Cracks("Cracks", 2D) = "gray" {}
        _P0("P0 start dur frames", Vector) = (0, 3.2, 64, 0)
        _P1("P1 tiles hmax vmax", Vector) = (8, 30, 100, 0)
        _P2("P2 tileW tileH glow", Vector) = (66, 130, 6, 0)
        _ST0("ST0 style normal", Vector) = (1, 0.6, 0, 0)
        _ST1("ST1 rough metal spec", Vector) = (0.75, 0, 0.3, 0)
        _ST2("ST2 detail cycle relief", Vector) = (0.008, 1.4, 2.5, 0)
        _DeepColor("DeepColor", Vector) = (0.02, 0, 0, 0)
        _MainColor("MainColor", Vector) = (1, 0.1, 0.01, 0)
        _HotColor("HotColor", Vector) = (1, 0.63, 0.16, 0)
        _CrustColor("CrustColor", Vector) = (0.007, 0.005, 0.005, 0)
        _SkySpec("SkyLight specular scale", Float) = 0.45
    }
    SubShader
    {
        Tags { "RenderType" = "TransparentCutout" "Queue" = "AlphaTest" "RenderPipeline" = "UniversalPipeline" }
        HLSLINCLUDE
        #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl"
        #include "UeParityCommon.hlsl"
        TEXTURE2D(Field); TEXTURE2D(Cracks);
        SamplerState sampler_linear_repeat;
        SamplerState sampler_trilinear_repeat;
        #define FieldSampler sampler_linear_repeat
        #define CracksSampler sampler_trilinear_repeat
        #define Texture2DSample(t, s, uv) SAMPLE_TEXTURE2D(t, s, uv)
        #define Texture2DSampleLevel(t, s, uv, l) SAMPLE_TEXTURE2D_LOD(t, s, uv, l)
        CBUFFER_START(UnityPerMaterial)
            float4 _P0, _P1, _P2, _ST0, _ST1, _ST2, _DeepColor, _MainColor, _HotColor, _CrustColor;
            float _SkySpec;
        CBUFFER_END
        #include "UeFluidNodes.hlsl"

        // UE local cm <-> Unity local m (mesh axis map)
        float3 UeLocalCmToUnity(float3 o) { return float3(o.y, o.z, o.x) * 0.01; }
        float3 UnityLocalToUeCm(float3 p) { return float3(p.z, p.x, p.y) * 100.0; }

        struct A { float4 positionOS : POSITION; float2 uv : TEXCOORD0; };
        float3 FluidOffsetOS(A a, out float3 lpUe)
        {
            lpUe = UnityLocalToUeCm(a.positionOS.xyz);
            return UeLocalCmToUnity(FluidVert(a.uv, _TreeTime, _P0.xyz, _P1.xyz, lpUe, _P2.xyz, _ST0.xyz, _ST1.xyz, _ST2.xyz));
        }
        ENDHLSL

        Pass
        {
            Name "UEFluid"
            Tags { "LightMode" = "UniversalForward" }
            Cull Back
            ZWrite On
            HLSLPROGRAM
            #pragma vertex vert
            #pragma fragment frag
            #pragma target 4.5
            #pragma multi_compile _ _MAIN_LIGHT_SHADOWS _MAIN_LIGHT_SHADOWS_CASCADE
            #pragma multi_compile_fragment _ _SHADOWS_SOFT
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Lighting.hlsl"
            struct V { float4 cs : SV_POSITION; float2 uv : TEXCOORD0; float3 ws : TEXCOORD1; float3 lpUe : TEXCOORD2; };
            V vert(A a)
            {
                V o; float3 lp;
                float3 p = a.positionOS.xyz + FluidOffsetOS(a, lp);
                o.ws = TransformObjectToWorld(p); o.cs = TransformWorldToHClip(o.ws);
                o.uv = a.uv; o.lpUe = lp;   // UE LocalPosition: the WPO is vertical only, xy are what the detail fields read
                return o;
            }

            // UE SkyLight specular stand-in (same as UeVat): calibrated ambient probe in the reflected direction,
            // black lower hemisphere, split-sum EnvBRDFApprox with a coloured F0
            float3 SkySpec(float3 n, float3 v, float rough, float3 f0)
            {
                float3 r = reflect(-v, n);
                float3 sky = max(SampleSH(r), 0.0) * saturate(1.0 + r.y * 4.0);
                float nv = saturate(dot(n, v));
                float4 c0 = float4(-1, -0.0275, -0.572, 0.022), c1 = float4(1, 0.0425, 1.04, -0.04);
                float4 q = rough * c0 + c1;
                float a004 = min(q.x * q.x, exp2(-9.28 * nv)) * q.x + q.y;
                float2 ab = float2(-1.04, 1.04) * a004 + q.zw;
                return sky * (f0 * ab.x + ab.y);
            }

            half4 frag(V i) : SV_Target
            {
                float T = _TreeTime;
                float3 P0 = _P0.xyz, P1 = _P1.xyz, P2 = _P2.xyz, ST0 = _ST0.xyz, ST1 = _ST1.xyz, ST2 = _ST2.xyz;
                clip(FluidMask(i.uv, T, P0, P1) - 1.0 / 3.0);
                float3 nUe = FluidNormal(i.uv, T, P0, P1, i.lpUe, P2, ST0, ST1, ST2);
                float3 n = normalize(TransformObjectToWorldDir(float3(nUe.y, nUe.z, nUe.x), false));
                float3 base = saturate(FluidBase(i.uv, T, P0, P1, i.lpUe, P2, ST0, ST1, ST2, _DeepColor.xyz, _MainColor.xyz, _HotColor.xyz, _CrustColor.xyz));
                float3 emis = FluidEmissive(i.uv, T, P0, P1, i.lpUe, P2, ST0, ST1, ST2, _DeepColor.xyz, _MainColor.xyz, _HotColor.xyz, _CrustColor.xyz);
                float3 surf = FluidSurface(i.uv, T, P0, P1, i.lpUe, P2, ST0, ST1, ST2);
                float rough = clamp(surf.x, 0.02, 1.0), metal = saturate(surf.y), spec = saturate(surf.z);
                float3 diff = base * (1.0 - metal);
                float3 f0 = lerp(0.08 * spec.xxx, base, metal);
                float3 v = normalize(GetWorldSpaceViewDir(i.ws));
                Light L = GetMainLight(TransformWorldToShadowCoord(i.ws));
                float3 h = normalize(L.direction + v);
                float nl = saturate(dot(n, L.direction)), nh = saturate(dot(n, h)), nv = saturate(dot(n, v)), vh = saturate(dot(v, h));
                float a = rough * rough, a2 = a * a;
                float dd = (nh * a2 - nh) * nh + 1.0;
                float D = a2 / (PI * dd * dd);
                float vis = 0.5 / (nl * (nv * (1.0 - a) + a) + nv * (nl * (1.0 - a) + a) + 1e-5);
                float fc = pow(1.0 - vh, 5.0);
                float3 F = saturate(50.0 * f0.g) * fc + (1.0 - fc) * f0;
                float3 sunC = L.color * L.shadowAttenuation;
                float3 col = sunC * nl * (diff + PI * D * vis * F)
                           + diff * SampleSH(n) + SkySpec(n, v, rough, f0) * _SkySpec + emis;
                return half4(col, 1);
            }
            ENDHLSL
        }

        Pass
        {
            Name "ShadowCaster"
            Tags { "LightMode" = "ShadowCaster" }
            ZWrite On ZTest LEqual ColorMask 0 Cull Back
            HLSLPROGRAM
            #pragma vertex sv
            #pragma fragment sf
            #pragma target 4.5
            #include "Packages/com.unity.render-pipelines.core/ShaderLibrary/CommonMaterial.hlsl"
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Shadows.hlsl"
            float3 _LightDirection;
            struct SV { float4 cs : SV_POSITION; float2 uv : TEXCOORD0; };
            SV sv(A a)
            {
                SV o; float3 lp;
                float3 ws = TransformObjectToWorld(a.positionOS.xyz + FluidOffsetOS(a, lp));
                o.cs = TransformWorldToHClip(ApplyShadowBias(ws, float3(0, 1, 0), _LightDirection));
                #if UNITY_REVERSED_Z
                o.cs.z = min(o.cs.z, UNITY_NEAR_CLIP_VALUE);
                #else
                o.cs.z = max(o.cs.z, UNITY_NEAR_CLIP_VALUE);
                #endif
                o.uv = a.uv;
                return o;
            }
            half4 sf(SV i) : SV_Target { clip(FluidMask(i.uv, _TreeTime, _P0.xyz, _P1.xyz) - 1.0 / 3.0); return 0; }
            ENDHLSL
        }
    }
}
