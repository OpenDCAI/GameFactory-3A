// ParityStage depth pass: opaque renderers are re-rendered with this material into a float target, writing the
// view-axis distance in metres (UE SceneDepth / 100). Translucent effects are skipped, like UE SceneDepth.
Shader "VFXGen/UEParity/ParityDepth"
{
    SubShader
    {
        Tags { "RenderType" = "Opaque" "RenderPipeline" = "UniversalPipeline" "Queue" = "Geometry" }
        Pass
        {
            Tags { "LightMode" = "UniversalForward" }
            Cull Off ZWrite On ZTest LEqual
            HLSLPROGRAM
            #pragma vertex vert
            #pragma fragment frag
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl"
            struct A { float4 pos : POSITION; };
            struct V { float4 cs : SV_POSITION; float eye : TEXCOORD0; };
            V vert(A a)
            {
                V o;
                float3 ws = TransformObjectToWorld(a.pos.xyz);
                o.cs = TransformWorldToHClip(ws);
                o.eye = -TransformWorldToView(ws).z;
                return o;
            }
            float4 frag(V i) : SV_Target { return float4(i.eye, 0, 0, 1); }
            ENDHLSL
        }
    }
}
