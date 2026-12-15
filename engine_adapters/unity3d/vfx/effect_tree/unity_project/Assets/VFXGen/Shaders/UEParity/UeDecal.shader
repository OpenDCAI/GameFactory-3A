// Ground decals of the extended preset (carrier topology "decal"). UE places a DecalActor pointing down with a
// deferred-decal material: emissive = mask.r x colour x intensity x envelope, opacity = mask.r x envelope x opacity,
// and the scene receives emissive x opacity on every opaque surface inside the decal's box.
// Here the box is a cube drawn after the opaque scene: the position of the surface behind each pixel comes from the
// opaque depth target (_UeSceneDepthM, view-axis metres) and, in the cube's own axes, gives the decal UV.
Shader "VFXGen/UEParity/Decal"
{
    Properties
    {
        _Mask("Mask", 2D) = "white" {}
        _Tint("Tint", Vector) = (1, 0.6, 0.2, 0)
        _Env("Start A C S", Vector) = (0, 0.1, 0.1, 2)
        _Shape("D Rot RotSpeed Expand", Vector) = (0.5, 0, 0, 1)
        _Level("Intensity Opacity", Vector) = (2, 1, 0, 0)
    }
    SubShader
    {
        Tags { "RenderType" = "Transparent" "Queue" = "Transparent-100" "RenderPipeline" = "UniversalPipeline" "IgnoreProjector" = "True" }
        Pass
        {
            Tags { "LightMode" = "UniversalForward" }
            Blend One One
            ZWrite Off ZTest Always Cull Front
            HLSLPROGRAM
            #pragma vertex vert
            #pragma fragment frag
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl"
            #include "UeParityCommon.hlsl"
            TEXTURE2D(_Mask); SAMPLER(sampler_Mask);
            TEXTURE2D(_UeSceneDepthM); SAMPLER(sampler_UeSceneDepthM);
            CBUFFER_START(UnityPerMaterial)
                float4 _Mask_ST, _Tint, _Env, _Shape, _Level;
            CBUFFER_END
            struct A { float4 pos : POSITION; };
            struct V { float4 cs : SV_POSITION; float3 ws : TEXCOORD0; float eye : TEXCOORD1; };
            V vert(A a)
            {
                V o;
                o.ws = TransformObjectToWorld(a.pos.xyz);
                o.cs = TransformWorldToHClip(o.ws);
                o.eye = -TransformWorldToView(o.ws).z;
                return o;
            }
            half4 frag(V i) : SV_Target
            {
                float scene = SAMPLE_TEXTURE2D(_UeSceneDepthM, sampler_UeSceneDepthM, i.cs.xy / _ScaledScreenParams.xy).r;
                float3 wp = _WorldSpaceCameraPos + (i.ws - _WorldSpaceCameraPos) * (scene / max(i.eye, 1e-4));
                float3 os = TransformWorldToObject(wp) * 2.0;                 // the cube is 1 m wide: -1 .. 1
                float inbox = step(abs(os.x), 1.0) * step(abs(os.y), 1.0) * step(abs(os.z), 1.0);
                // UE: DecalUVs = (decal z, decal y) * 0.5 + 0.5; the cube's Unity axes are (UE y, UE z, UE x)
                float2 duv = float2(os.y, os.x) * 0.5 + 0.5;
                float Start = _Env.x, A = _Env.y, C = _Env.z, S = _Env.w, D = _Shape.x;
                float t = _TreeTime;
                float env = 0.0;
                float a1 = Start + A, a2 = Start + A + C + S, a3 = Start + A + C + S + D;
                if (t >= Start && t < a1) env = saturate((t - Start) / max(A, 1e-3));
                else if (t >= a1 && t < a2) env = 1.0;
                else if (t >= a2 && t < a3) env = saturate(1.0 - (t - a2) / max(D, 1e-3));
                float grow = lerp(_Shape.w, 1.0, smoothstep(Start, Start + max(A, 1e-3), t));
                float ang = radians(_Shape.y + _Shape.z * max(t - Start, 0.0));
                float2 p = (duv - 0.5) / max(grow, 1e-3);
                float2 q = float2(p.x * cos(ang) - p.y * sin(ang), p.x * sin(ang) + p.y * cos(ang)) + 0.5;
                float inside = step(0.0, q.x) * step(q.x, 1.0) * step(0.0, q.y) * step(q.y, 1.0);
                float k = SAMPLE_TEXTURE2D(_Mask, sampler_Mask, q).r * env * inside * inbox;
                return half4(k * _Tint.rgb * _Level.x * saturate(k * _Level.y), 0);
            }
            ENDHLSL
        }
    }
}
