// Port of M_VFX_SixWay (tree_compile_b.py): six-way lightmap smoke cards, translucent, lit by a
// torch (directional) and a core point light inside the volume. Cards are degenerate quads expanded
// toward the camera; both Custom nodes run verbatim in UE space (cm, Z up). TexA/TexB are linear.
Shader "VFXGen/UEParity/SixWay"
{
    Properties
    {
        _TexA("TexA (R/L/T, A)", 2D) = "black" {}
        _TexB("TexB (B/F/Bk)", 2D) = "black" {}
        _P4("P4 Start Dur Dissipate", Vector) = (0, 3, 0, 0)
        _P5("P5 Size Drift Tumble", Vector) = (120, 6, 0.35, 0)
        _P6("P6 CoreRadius AlphaGain", Vector) = (220, 1, 0, 0)
        _P7("P7 cols rows fps", Vector) = (8, 8, 18, 0)
        _TorchDirWS("TorchDirWS", Vector) = (0.15, 0, -1, 0)
        _TorchColor("TorchColor", Vector) = (2.4, 1.1, 0.35, 0)
        _CoreCenterWS("CoreCenterWS", Vector) = (0, 0, 160, 0)
        _CoreColor("CoreColor", Vector) = (1.6, 2.6, 5, 0)
        _AmbientColor("AmbientColor", Vector) = (0.1, 0.11, 0.14, 0)
    }
    SubShader
    {
        Tags { "RenderType" = "Transparent" "Queue" = "Transparent" "RenderPipeline" = "UniversalPipeline" "IgnoreProjector" = "True" }
        Pass
        {
            Name "UESixWay"
            Tags { "LightMode" = "UniversalForward" }
            Blend SrcAlpha OneMinusSrcAlpha
            ZWrite Off
            Cull Off

            HLSLPROGRAM
            #pragma vertex vert
            #pragma fragment frag
            #pragma target 4.5
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl"
            #include "UeParityCommon.hlsl"

            TEXTURE2D(_TexA); SAMPLER(sampler_TexA);
            TEXTURE2D(_TexB); SAMPLER(sampler_TexB);

            CBUFFER_START(UnityPerMaterial)
                float4 _TexA_ST, _TexB_ST;
                float4 _P4, _P5, _P6, _P7, _TorchDirWS, _TorchColor, _CoreCenterWS, _CoreColor, _AmbientColor;
            CBUFFER_END

            struct Attributes { float4 positionOS : POSITION; float2 uv : TEXCOORD0; };
            struct Varyings { float4 positionCS : SV_POSITION; float2 uv : TEXCOORD0; float3 worldUe : TEXCOORD1; };

            Varyings vert(Attributes v)
            {
                Varyings o;
                float3 ws = TransformObjectToWorld(v.positionOS.xyz);
                float3 WorldPos = UnityToUeCm(ws);
                float TreeTime = _TreeTime;
                float2 c = v.uv - 0.5;
                float idx = frac(sin(dot(WorldPos * 0.01, float3(12.9898, 78.233, 37.719))) * 43758.5453);
                float Start = _P4.x; float Dur = max(_P4.y, 1e-3);
                float t = saturate((TreeTime - Start) / Dur);
                float env = smoothstep(0.0, 0.15, t);
                float Size = _P5.x * (0.85 + 0.3 * idx) * env; float Drift = _P5.y;
                float3 jit = float3(sin(TreeTime * 0.7 + idx * 61.0), sin(TreeTime * 0.9 + idx * 37.0),
                                    sin(TreeTime * 0.6 + idx * 17.0)) * Drift;
                float3 right = UnityDirToUe(UNITY_MATRIX_V[0].xyz);
                float3 up = UnityDirToUe(UNITY_MATRIX_V[1].xyz);
                float3 off = jit + (right * c.x + up * c.y) * Size;
                o.positionCS = TransformWorldToHClip(ws + UeCmToUnity(off));
                o.uv = v.uv;
                o.worldUe = WorldPos;
                return o;
            }

            half4 frag(Varyings i) : SV_Target
            {
                float TreeTime = _TreeTime;
                float3 WorldPos = i.worldUe;
                float2 UV0 = i.uv;
                float idx = frac(sin(dot(WorldPos * 0.01, float3(12.9898, 78.233, 37.719))) * 43758.5453);
                float Start = _P4.x; float Dur = max(_P4.y, 1e-3);
                float t = saturate((TreeTime - Start) / Dur);
                float env = smoothstep(0.0, 0.15, t) * (1.0 - smoothstep(0.85, 1.0, t) * _P4.z);
                float ang = idx * 6.2831853 + TreeTime * _P5.z * (idx - 0.5);
                float2 uv = UV0 - 0.5;
                float2 ruv = float2(uv.x * cos(ang) - uv.y * sin(ang), uv.x * sin(ang) + uv.y * cos(ang)) + 0.5;
                float cols = _P7.x; float rows = _P7.y; float fps = _P7.z;
                float frames = cols * rows;
                float f = floor(frac(TreeTime * fps / frames + idx) * frames);
                float2 cell = float2(fmod(f, cols), floor(f / cols));
                float2 auv = (saturate(ruv) + cell) / float2(cols, rows);
                float4 A = SAMPLE_TEXTURE2D(_TexA, sampler_TexA, auv);
                float3 B = SAMPLE_TEXTURE2D(_TexB, sampler_TexB, auv).rgb;
                float3 R = UnityDirToUe(UNITY_MATRIX_V[0].xyz);
                float3 U = UnityDirToUe(UNITY_MATRIX_V[1].xyz);
                float3 F = UnityDirToUe(UNITY_MATRIX_V[2].xyz);   // -ViewForward: toward the camera
                float3 Lt = normalize(_TorchDirWS.xyz);
                float3 lt = float3(dot(Lt, R), dot(Lt, U), dot(Lt, F));
                float3 Lc = normalize(_CoreCenterWS.xyz - WorldPos);
                float3 lc = float3(dot(Lc, R), dot(Lc, U), dot(Lc, F));
                float sixT = max(0, lt.x) * A.r + max(0, -lt.x) * A.g + max(0, lt.y) * A.b + max(0, -lt.y) * B.r + max(0, lt.z) * B.g + max(0, -lt.z) * B.b;
                float sixC = max(0, lc.x) * A.r + max(0, -lc.x) * A.g + max(0, lc.y) * A.b + max(0, -lc.y) * B.r + max(0, lc.z) * B.g + max(0, -lc.z) * B.b;
                float ambient = (A.r + A.g + A.b + B.r + B.g + B.b) / 6.0;
                float dCore = length(_CoreCenterWS.xyz - WorldPos);
                float coreAtt = 1.0 / (1.0 + pow(dCore / max(_P6.x, 1.0), 2.0));
                float3 col = sixT * _TorchColor.xyz + sixC * _CoreColor.xyz * coreAtt + ambient * _AmbientColor.xyz;
                float disc = 1.0 - smoothstep(0.42, 0.5, length(UV0 - 0.5));
                return half4(col, saturate(A.a * disc * env * _P6.y));
            }
            ENDHLSL
        }
    }
}
