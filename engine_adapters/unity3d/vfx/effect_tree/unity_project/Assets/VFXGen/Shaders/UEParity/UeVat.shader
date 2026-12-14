// Port of the UE VAT goo masters (built by the UE data pipeline, shipped in the UE project):
//   vertex: frame f = floor(frac(t * rate) * frames); vertex i at row i / cols (+ f * rowsPerFrame),
//           offset = VAT(u, v) * span + min (UE local cm) added before the object transform (WPO)
//   pixel:  LUT u = saturate(0.5 + (|LocalPos| / R - 1) * k); Fresnel(exp 1.6, base 0.1)
//           unlit (M_VFX_GooVat): Emissive = LUT * (0.35 + 0.9 F) * Intensity, translucent, Opacity param
//           lit   (GooMetaball / GooOfficial, Subsurface): BaseColor = LUT, Emissive x 0.12, rough .16, spec .7
Shader "VFXGen/UEParity/Vat"
{
    Properties
    {
        _VatTex("VAT positions", 2D) = "black" {}
        _LUTTex("LUT", 2D) = "white" {}
        _P0("rate frames gain", Vector) = (0.5, 64, 1, 0)
        _Meta0("offset min (cm)", Vector) = (0, 0, 0, 0)
        _Meta1("offset span (cm)", Vector) = (1, 1, 1, 0)
        _Meta2("radius cm, lut gain", Vector) = (60, 1.6, 0, 0)
        _Meta3("numVerts cols rowsPerFrame", Vector) = (1, 1, 1, 0)
        _Intensity("Intensity", Float) = 1.5
        _Opacity("Opacity", Float) = 0.82
        _Lit("Lit", Float) = 0
        _BlurScale("Motion-blur sub-sample scale", Float) = 1
        _VatCalib("sky spec, transmission scales", Vector) = (1, 1, 0, 0)
        _SSSColor("SSS colour", Vector) = (0.1, 0.42, 0.07, 0)
        _SrcBlend("SrcBlend", Float) = 5
        _DstBlend("DstBlend", Float) = 10
        _ZWrite("ZWrite", Float) = 0
    }
    SubShader
    {
        Tags { "RenderType" = "Transparent" "Queue" = "Transparent" "RenderPipeline" = "UniversalPipeline" }
        HLSLINCLUDE
        #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl"
        #include "UeParityCommon.hlsl"
        TEXTURE2D(_VatTex); SAMPLER(sampler_point_clamp_vat);
        TEXTURE2D(_LUTTex); SAMPLER(sampler_LUTTex);
        CBUFFER_START(UnityPerMaterial)
            float4 _VatTex_ST, _LUTTex_ST, _P0, _Meta0, _Meta1, _Meta2, _Meta3, _SSSColor, _VatCalib;
            float _Intensity, _Opacity, _Lit, _BlurScale, _SrcBlend, _DstBlend, _ZWrite;
        CBUFFER_END
        SamplerState sampler_point_clamp;


        // UE local cm <-> Unity local m (same axis map as the meshes)
        float3 UeLocalCmToUnity(float3 o) { return float3(o.y, o.z, o.x) * 0.01; }
        float3 UnityLocalToUeCm(float3 p) { return float3(p.z, p.x, p.y) * 100.0; }

        float3 VatOffset(float idx, float t)
        {
            float rate = _P0.x, nFrames = _P0.y, gain = _P0.z;
            float cols = _Meta3.y, rows = max(_Meta3.z, 1.0);
            float f = floor(frac(t * rate) * nFrames);
            float rowIn = floor(idx / cols);
            float colIn = idx - rowIn * cols;
            float u = (colIn + 0.5) / cols;
            float v = (f * rows + rowIn + 0.5) / (nFrames * rows);
            float3 s = SAMPLE_TEXTURE2D_LOD(_VatTex, sampler_point_clamp, float2(u, v), 0).rgb;
            return (s * _Meta1.xyz + _Meta0.xyz) * gain;
        }

        // current offset, pushed along UE's per-vertex velocity (previous render frame = t - 1/30)
        float3 VatOffsetBlurred(float idx)
        {
            float3 o = VatOffset(idx, _TreeTime);
            // _BlurScale 0: the re-triangulated soup has no coherent per-vertex velocity to smear along
            float s = _UeVatBlur * _BlurScale;
            if (abs(s) > 1e-5) o += s * (o - VatOffset(idx, _TreeTime - 1.0 / 30.0));
            return o;
        }
        ENDHLSL

        Pass
        {
            Name "UEVat"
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
            // UE SkyLight specular stand-in: the stage SkyLight (captured sky, lower hemisphere black) is
            // ~5x dimmer than the directly seen SkyAtmosphere; its radiance is approximated by the calibrated
            // ambient probe in the reflected direction. Split-sum EnvBRDFApprox (Karis) for the GGX lobe.
            float3 UeSkySpecular(float3 n, float3 v, float rough, float f0)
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
            struct A { float4 positionOS : POSITION; float3 normalOS : NORMAL; float2 uv2 : TEXCOORD1; };
            struct V { float4 cs : SV_POSITION; float3 ws : TEXCOORD0; float3 nws : TEXCOORD1; float3 localUe : TEXCOORD2; };
            V vert(A a)
            {
                V o;
                float3 off = UeLocalCmToUnity(VatOffsetBlurred(a.uv2.x));
                float3 p = a.positionOS.xyz + off;
                o.ws = TransformObjectToWorld(p);
                o.cs = TransformWorldToHClip(o.ws);
                o.nws = TransformObjectToWorldNormal(a.normalOS);
                o.localUe = UnityLocalToUeCm(p);
                return o;
            }
            half4 frag(V i, bool front : SV_IsFrontFace) : SV_Target
            {
                float r = length(i.localUe) / max(_Meta2.x, 1e-3);
                float lu = saturate(0.5 + (r - 1.0) * _Meta2.y);
                float3 lut = SAMPLE_TEXTURE2D(_LUTTex, sampler_LUTTex, float2(lu, 0.5)).rgb;
                float3 v = normalize(GetWorldSpaceViewDir(i.ws));
                // UE parity: SM_GooVat / SM_GooMetaball / SM_GooOfficial carry zero vertex normals (exported
                // OBJ: every vn = 0), so UE's pixel normal normalize(0) is NaN. The Fresnel node's
                // max(0, N.V) drops the NaN (D3D min/max) -> Fresnel = 1 on every pixel; the deferred
                // GBuffer stores the NaN normal as 0 -> every lit pixel decodes to (-1,-1,-1)/sqrt(3)
                // (same vector in Unity axes). Shading therefore varies only with the deformation LUT.
                float3 emis = lut * (0.35 + 0.9) * _Intensity;
                if (_Lit < 0.5) return half4(emis, saturate(_Opacity));
                float3 n = -0.57735027 * float3(1, 1, 1);
                Light L = GetMainLight(TransformWorldToShadowCoord(i.ws));
                float rough = 0.16, a = rough * rough, a2 = a * a;
                float3 h = normalize(L.direction + v);
                float nl = saturate(dot(n, L.direction)), nh = saturate(dot(n, h)), nv = saturate(dot(n, v)), vh = saturate(dot(v, h));
                // DefaultLit part of MSM_Subsurface: Lambert + GGX (D_GGX, Vis_SmithJointApprox, F_Schlick,
                // specular .7 -> F0 .056); Unity light colours carry 1/pi, so the lobe is scaled by pi
                float dd = (nh * a2 - nh) * nh + 1.0;
                float D = a2 / (PI * dd * dd);
                float vis = 0.5 / (nl * (nv * (1.0 - a) + a) + nv * (nl * (1.0 - a) + a) + 1e-5);
                float fc = pow(1.0 - vh, 5.0);
                float F = fc + (1.0 - fc) * 0.056;
                float3 sunC = L.color * L.shadowAttenuation;
                float3 direct = sunC * nl * (lut + PI * D * vis * F);
                // MSM_Subsurface transmission (UE 5.7 SubsurfaceBxDF, opacity .6, AO 1, no in-scatter: the sun is
                // on the camera side): E * lerp(1, wrapped N.L, .6) / (2 pi) * SubsurfaceColor
                float wrapped = pow(saturate(dot(n, L.direction) / 1.5 + 1.0 / 3.0), 1.5) * (2.5 / 1.5);
                float3 trans = sunC * lerp(1.0, wrapped, 0.6) * 0.5 * _SSSColor.rgb * _VatCalib.y;
                // _VatCalib (stage_calib vat_sky_spec / vat_transmission): the SkyLight cubemap and the
                // transmission thickness are not exported; both scales are fitted to UE frames (fit_vat note)
                float3 col = direct + trans + lut * SampleSH(n) + UeSkySpecular(n, v, rough, 0.056) * _VatCalib.x + emis * 0.12;
                if (_UeDebug > 1.5)
                {   // term views for calibration: 2 direct, 3 transmission, 4 sky diffuse, 5 sky specular, 6 emissive, 7 (N.L, N.V, N.H)
                    int m = (int)round(_UeDebug);
                    float3 o = m == 2 ? direct : m == 3 ? trans : m == 4 ? lut * SampleSH(n) : m == 5 ? UeSkySpecular(n, v, rough, 0.056) * _VatCalib.x
                             : m == 6 ? emis * 0.12 : float3(dot(n, L.direction), dot(n, v), dot(n, h));
                    return half4(o, 1);
                }
                return half4(col, 1);
            }
            ENDHLSL
        }

        // UE: the masked (lit) goo masters cast shadows with the same WPO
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
            struct SA { float4 positionOS : POSITION; float3 normalOS : NORMAL; float2 uv2 : TEXCOORD1; };
            float4 sv(SA a) : SV_POSITION
            {
                float3 p = a.positionOS.xyz + UeLocalCmToUnity(VatOffsetBlurred(a.uv2.x));
                float3 ws = TransformObjectToWorld(p);
                float4 cs = TransformWorldToHClip(ApplyShadowBias(ws, TransformObjectToWorldNormal(a.normalOS), _LightDirection));
                #if UNITY_REVERSED_Z
                cs.z = min(cs.z, UNITY_NEAR_CLIP_VALUE);
                #else
                cs.z = max(cs.z, UNITY_NEAR_CLIP_VALUE);
                #endif
                return cs;
            }
            half4 sf() : SV_Target { clip(_Lit - 0.5); return 0; }
            ENDHLSL
        }
    }
}
