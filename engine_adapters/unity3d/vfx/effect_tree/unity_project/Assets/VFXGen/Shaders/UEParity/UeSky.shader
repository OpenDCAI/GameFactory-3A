// Stand-in for the UE ChoreoStage sky (SkyAtmosphere at dusk + height fog): radiance by elevation
// from a 1D table (_SkyTable, u = elevation mapped from -20..90 degrees) with a mild azimuth term
// toward the sun. The table is calibrated against UE frames (stage_calib.json), not derived.
Shader "VFXGen/UEParity/Sky"
{
    Properties
    {
        _SkyTable("Sky radiance by elevation", 2D) = "gray" {}
        _SunDir("Direction toward the sun", Vector) = (0, 0.4, -1, 0)
        _SunGlow("Sun glow (rgb) and exponent (a)", Vector) = (0, 0, 0, 8)
        _SkyScale("Sky scale", Float) = 1
    }
    SubShader
    {
        Tags { "Queue" = "Background" "RenderType" = "Background" "PreviewType" = "Skybox" "RenderPipeline" = "UniversalPipeline" }
        Cull Off ZWrite Off
        Pass
        {
            HLSLPROGRAM
            #pragma vertex vert
            #pragma fragment frag
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl"
            TEXTURE2D(_SkyTable); SAMPLER(sampler_SkyTable);
            CBUFFER_START(UnityPerMaterial)
                float4 _SkyTable_ST; float4 _SunDir; float4 _SunGlow; float _SkyScale;
            CBUFFER_END
            struct A { float4 pos : POSITION; };
            struct V { float4 cs : SV_POSITION; float3 dir : TEXCOORD0; };
            V vert(A a) { V o; o.cs = TransformObjectToHClip(a.pos.xyz); o.dir = a.pos.xyz; return o; }
            half4 frag(V i) : SV_Target
            {
                float3 d = normalize(i.dir);
                float elev = degrees(asin(clamp(d.y, -1.0, 1.0)));
                float u = saturate((elev + 20.0) / 110.0);
                float3 c = SAMPLE_TEXTURE2D_LOD(_SkyTable, sampler_SkyTable, float2(u, 0.5), 0).rgb * _SkyScale;
                float s = saturate(dot(d, normalize(_SunDir.xyz)));
                c += _SunGlow.rgb * pow(s, _SunGlow.a);
                return half4(c, 1);
            }
            ENDHLSL
        }
    }
}
