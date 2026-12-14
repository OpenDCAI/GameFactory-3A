using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;

namespace VFXGen.UEParity
{
    /// <summary>
    /// Custom materials: carriers[].appearance.params.custom_material (also read from appearance.custom_material).
    /// Port of the UE extended executor (executor_ue/engine/ue_render_agent/agent_ext.py: CUSTOM_MAT_HLSL,
    /// build_custom_material, CARD_CUSTOM_HLSL, card_custom_pix). On with the compiler flag custom_material
    /// (run_trees.py --preset extended).
    ///
    ///   meshes / strips   one generated shader per element replaces the material of every mesh the element placed.
    ///   billboards        the card master keeps shape, motion, life and envelope; only its final colour and
    ///                     opacity are replaced.
    ///
    /// The tree's hlsl is pasted as it is (Unity compiles HLSL): it reads uv, TreeTime, env, m, Fres (cards also
    /// a, col, idx, prog) and writes em / op. This class only writes the shader source; UeSceneBuilder compiles it
    /// through UeSceneBuilder.ShaderFromSource and falls back to the element's default material when it does not
    /// compile (reported in CompiledTree.customErrors).
    ///
    /// refraction (UE: lighting = distortion): the scene without the refracting surfaces is rendered first
    /// (UeParityRenderer.SceneColor) and read with a screen offset. Not ported from UE: refraction on a lit material,
    /// the approximate lighting of lit cards.
    /// </summary>
    public sealed partial class UeCompiler
    {
        /// <summary>Compiler flag custom_material.</summary>
        public bool CUSTOM_MATERIAL;
        /// <summary>Source of UePoints.shader (the card master). Set by the host before Compile().</summary>
        public static string PointsShaderSource;

        const string CM_INCLUDES = "Assets/VFXGen/Shaders/UEParity/";
        static readonly Dictionary<string, string> CM_NOT_PORTED = new Dictionary<string, string>();
        // UE refraction (RM_2D_OFFSET, agent_ext.REFRACT_HLSL): the scene behind the surface is read at a screen offset = a
        // lens term along the view-space normal plus a slow ripple. UE draws both faces of the surface into one offset
        // buffer and shifts the picture once by the sum. Here the picture without the refracting surfaces is in
        // _UeSceneColor, and the surface adds the difference between the shifted and the unshifted read (premultiplied
        // blend). To shift once, a closed shape draws one layer of faces and adds the other layer's share itself: a
        // second ripple, and no lens term (the two faces' normals mirror each other across the view axis, so their lens
        // terms cancel); its tint is that of the two layers blended. A flat sheet is one layer and keeps both terms. A
        // shape UE builds without normals does not refract in UE: the offset is zero.
        // @RSX@ / @RSY@: UE view space -> screen uv; sign and scale (REFR_SCALE) measured on UE renders.
        // UE's output stage drops invalid values: a NaN or infinite emissive adds nothing and a NaN opacity is 0.
        // Without this one such pixel turns the whole frame black in the bloom. Each test alone was seen to be
        // compiled away in one of the two shaders, so all of them are used.
        const string CM_FINITE = "            float UeFinite1(float x) { bool bad = isnan(x) || isinf(x) || !(x == x) || !(abs(x) <= 3.0e38)"
            + " || (asuint(x) & 0x7F800000u) == 0x7F800000u; return bad ? 0.0 : x; }\n"
            + "            float3 UeFinite(float3 v) { return float3(UeFinite1(v.x), UeFinite1(v.y), UeFinite1(v.z)); }\n"
            + "            float UeNotNaN(float x) { bool bad = isnan(x) || !(x == x) || (asuint(x) & 0x7FFFFFFFu) > 0x7F800000u;"
            + " return bad ? 0.0 : x; }\n";
        const string CM_REFRACT = @"                float ramp = (0.012 + 0.03 * @RS@) * @RK@;
                float rn2 = dot(i.normalWS, i.normalWS);
                float3 rnv = rn2 < 1e-12 ? float3(0, 0, 0)
                    : TransformWorldToViewDir(((front || _UeFresnelFlip < 0.5) ? i.normalWS : -i.normalWS) * rsqrt(rn2));
                float rfr = CustomFres(i.normalWS, i.positionWS, front);
                float2 rw = @RW@;
                float2 roff = (-rnv.xy * (0.5 + 1.5 * rfr) * @LENS@ + rw * 0.25) * ramp * float2(@RSX@, @RSY@) * step(1e-12, rn2);
                float2 suv = i.positionCS.xy / _ScaledScreenParams.xy;
                float3 bg0 = SAMPLE_TEXTURE2D(_UeSceneColor, sampler_UeSceneColor, suv).rgb;
                float3 bg1 = SAMPLE_TEXTURE2D(_UeSceneColor, sampler_UeSceneColor, saturate(suv + roff)).rgb;
                float ra = saturate(c.a);
                ra = @RO@;
                return half4(c.rgb * ra + (bg1 - bg0) * (1.0 - ra), ra);";
        const string CM_REFRACT_W = "float2(sin(@V@ * 23.0 + _TreeTime * 3.1) + sin(@U@ * 17.0 - _TreeTime * 2.3), "
                                  + "cos(@U@ * 19.0 + _TreeTime * 2.7) + sin(@V@ * 13.0 + _TreeTime * 1.9))";
        public const double REFR_SIGN_X = 1.0, REFR_SIGN_Y = -1.0, REFR_SCALE = 0.4;
        static readonly HashSet<string> REFR_SHEETS = new HashSet<string> {
            "plane", "disc", "disk", "ring", "quad", "facing_plane", "facing_disc", "facing_quad", "arc", "arc_ribbon", "crescent", "star" };
        static readonly HashSet<string> CM_TAKEN = new HashSet<string> {
            "uv", "UV", "TreeTime", "env", "m", "Fres", "em", "op", "a", "col", "idx", "prog", "t", "cut", "MaskTex", "MaskTexSampler",
            "LUTTex", "StructTex", "CustomField", "vert", "frag", "UeFinite1", "UeFinite", "UeNotNaN" };
        static readonly Regex CM_NAME = new Regex(@"^[A-Za-z][A-Za-z0-9_]*$");

        sealed class CustomFailed : Exception { public CustomFailed(string m) : base(m) { } }

        /// <summary>The element's custom material, or null.</summary>
        static Dictionary<string, object> CustomSpecOf(Dictionary<string, object> element)
        {
            var app = Py.D(Py.Get(Py.D(Py.L(Py.Get(element, "carriers")).FirstOrDefault()), "appearance"));
            if (Py.Get(app, "custom_material") is Dictionary<string, object> c1) return c1;
            return Py.Get(Py.D(Py.Get(app, "params")), "custom_material") as Dictionary<string, object>;
        }

        static string CmF(double v) => v.ToString("0.0#####", CultureInfo.InvariantCulture);

        /// <summary>agent_ext._hex: #rrggbb as rgb / 255 (taken as linear values, as UE does).</summary>
        static double[] CmHex(object c, double[] def = null)
        {
            try
            {
                string s = Convert.ToString(c, CultureInfo.InvariantCulture).TrimStart('#');
                return new[] { Convert.ToInt32(s.Substring(0, 2), 16) / 255.0, Convert.ToInt32(s.Substring(2, 2), 16) / 255.0,
                               Convert.ToInt32(s.Substring(4, 2), 16) / 255.0 };
            }
            catch (Exception) { return def ?? new[] { 1.0, 1.0, 1.0 }; }
        }

        static string CmV3(double[] v) => $"float3({CmF(v[0])}, {CmF(v[1])}, {CmF(v[2])})";

        sealed class CmCommon
        {
            public double su, sv, ei, fi, fp, op;
            public double[] em, fc;
            public bool hasEm, hasFz;
        }

        CmCommon CmRead(string eid, Dictionary<string, object> cm)
        {
            foreach (var kv in CM_NOT_PORTED)
            {
                var v = Py.Get(cm, kv.Key);
                if (v != null && !(v is bool b && !b))
                    Degrade(eid, $"custom_material.{kv.Key} ({kv.Value}) is not implemented in the Unity executor");
            }
            var fz = Py.Get(cm, "fresnel") as Dictionary<string, object>;
            var sc = Py.L(Py.Get(cm, "scroll"));
            object emissive = Py.Get(cm, "emissive") ?? "#ffffff";
            return new CmCommon {
                su = sc.Count > 0 ? Py.F(sc[0]) : 0.0, sv = sc.Count > 1 ? Py.F(sc[1]) : 0.0,
                em = CmHex(emissive), ei = Py.F(cm, "emissive_intensity", 2.0),
                fc = CmHex(fz != null && Py.Has(fz, "color") ? Py.Get(fz, "color") : emissive),
                fi = fz != null && fz.Count > 0 ? Py.F(fz, "intensity", 0.0) : 0.0,
                fp = fz != null && fz.Count > 0 ? Py.F(fz, "power", 3.0) : 3.0,
                op = Py.F(cm, "opacity", 1.0), hasEm = Py.Truthy(Py.Get(cm, "emissive")), hasFz = fz != null };
        }

        /// <summary>Declarations of the textures / scalars / vectors slots; fills the material's textures.</summary>
        string CmSlots(string eid, Dictionary<string, object> cm, MatSpec m, StringBuilder props)
        {
            var decl = new StringBuilder();
            var seen = new HashSet<string>();
            string NameOk(string nm, string what)
            {
                if (nm == null || !CM_NAME.IsMatch(nm) || CM_TAKEN.Contains(nm) || !seen.Add(nm))
                    throw new CustomFailed($"custom_material.{what} name '{nm}' cannot be used");
                return nm;
            }
            foreach (var kv in Py.D(Py.Get(cm, "textures")))
            {
                string nm = NameOk(kv.Key, "textures");
                string reference = Convert.ToString(kv.Value, CultureInfo.InvariantCulture);
                string r = assets.ResolveTextureRef(reference, $"{tag}/{eid}/custom_{nm}", null);
                string path = r != null ? assets.StructPath(r) : null;
                if (path == null || !File.Exists(path)) throw new CustomFailed($"custom_material.textures.{nm} was not found: {reference}");
                m.textures[nm] = path;
                props.Append($"        {nm}(\"{nm}\", 2D) = \"white\" {{}}\n");
                decl.Append($"            TEXTURE2D({nm}); SAMPLER(sampler_{nm});\n            #define {nm}Sampler sampler_{nm}\n");
            }
            foreach (var kv in Py.D(Py.Get(cm, "scalars")))
                decl.Append($"            static const float {NameOk(kv.Key, "scalars")} = {CmF(Py.F(kv.Value))};\n");
            foreach (var kv in Py.D(Py.Get(cm, "vectors")))
            {
                double[] rgb;
                if (kv.Value is string hs) rgb = CmHex(hs);
                else
                {
                    var l = Py.L(kv.Value);
                    rgb = new[] { l.Count > 0 ? Py.F(l[0]) : 0.0, l.Count > 1 ? Py.F(l[1]) : 0.0, l.Count > 2 ? Py.F(l[2]) : 0.0 };
                }
                decl.Append($"            static const float3 {NameOk(kv.Key, "vectors")} = {CmV3(rgb)};\n");
            }
            return decl.ToString();
        }

        static string CmIndent(string code, string pad) =>
            string.Join("\n", (code ?? "").Replace("\r\n", "\n").Split('\n').Select(l => pad + l));

        static string CmSafe(string s) => Regex.Replace(s ?? "x", @"[^A-Za-z0-9_]", "_");

        // ------------------------------------------------------------------ meshes and strips
        const string CM_MESH = @"// Generated: custom material of element @EID@ (port of the UE custom material:
// agent_ext.py CUSTOM_MAT_HLSL + build_custom_material). Time is the global _TreeTime.
Shader ""Hidden/VFXGen/UEParity/Custom/@NAME@""
{
    Properties
    {
        MaskTex(""MaskTex"", 2D) = ""white"" {}
@PROPS@    }
    SubShader
    {
        Tags { ""RenderType"" = ""@RTYPE@"" ""Queue"" = ""@QUEUE@"" ""RenderPipeline"" = ""UniversalPipeline"" ""IgnoreProjector"" = ""True"" }
        HLSLINCLUDE
            #include ""Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl""
            #include ""@INC@UeParityCommon.hlsl""

            TEXTURE2D(MaskTex); SAMPLER(sampler_MaskTex);
            #define MaskTexSampler sampler_MaskTex
@DECL@            // the sampling calls of a UE Custom node
            #define Texture2DSample(T, S, UV) SAMPLE_TEXTURE2D(T, S, UV)
            #define Texture2DSampleLevel(T, S, UV, L) SAMPLE_TEXTURE2D_LOD(T, S, UV, L)
            #define Texture2DSampleBias(T, S, UV, B) SAMPLE_TEXTURE2D_BIAS(T, S, UV, B)

            // MaterialExpressionFresnel of the two-sided material; UE's procedural meshes carry zero normals
            // (the node then reads 1 everywhere), as in UeTreeMaster.shader
            float CustomFres(float3 normalWS, float3 positionWS, bool front)
            {
                float n2 = dot(normalWS, normalWS);
                if (n2 < 1e-12) return 1.0;
                float3 nV = normalWS * rsqrt(n2);
                float3 N = (front || _UeFresnelFlip < 0.5) ? nV : -nV;
                float3 V = normalize(_WorldSpaceCameraPos - positionWS);
                return UeFresnel(N, V, @FP@);
            }

@FIN@
            // ---- UE Custom node (CUSTOM_MAT_HLSL); the constants are the tree's values ----
            float4 CustomField(float2 UV, float TreeTime, float Fres)
            {
                float t = saturate((TreeTime - @START@) / @DUR@);
                float env = smoothstep(0.0, @AIN@, t) * (1.0 - smoothstep(1.0 - @AOUT@, 1.0, t)) * step(0.0, TreeTime - @START@);
                float2 uv = UV + float2(@SU@, @SV@) * TreeTime;
                float m = @MASK@;
                float3 em = @EM@ * @EI@ * m + @FC@ * @FI@ * Fres * m;
                float op = saturate(@OP@ * lerp(m, 1.0, @ADD@) + @FI@ * Fres * 0.5 * m);
                float cut = lerp(1.0, 1.0 - smoothstep(0.42, 0.5, length(UV - 0.5)), @DISC@);
                {   // the tree's hlsl, in a scope of its own
@USER@
                }
                em = UeFinite(em); op = UeNotNaN(op);
                em *= cut; op *= cut;
                em *= lerp(1.0, saturate(op), @ADD@);
                return float4(em * env, saturate(op) * env);
            }

            struct Attributes { float4 positionOS : POSITION; float3 normalOS : NORMAL; float2 uv : TEXCOORD0; };
            struct Varyings
            {
                float4 positionCS : SV_POSITION;
                float2 uv : TEXCOORD0;
                float3 normalWS : TEXCOORD1;
                float3 positionWS : TEXCOORD2;
            };
        ENDHLSL

        Pass
        {
            Name ""UEForward""
            Tags { ""LightMode"" = ""UniversalForward"" }
            Blend @SRC@ @DST@
            ZWrite @ZW@
            Cull @CULL@

            HLSLPROGRAM
            #pragma vertex vert
            #pragma fragment frag
            #pragma target 4.5
            #pragma multi_compile _ _MAIN_LIGHT_SHADOWS _MAIN_LIGHT_SHADOWS_CASCADE
            #pragma multi_compile _ _ADDITIONAL_LIGHTS
            #pragma multi_compile_fragment _ _SHADOWS_SOFT
            #define _ENVIRONMENTREFLECTIONS_OFF 1
            #include ""Packages/com.unity.render-pipelines.universal/ShaderLibrary/Lighting.hlsl""
            #include ""@INC@UeParityLighting.hlsl""

            Varyings vert(Attributes v)
            {
                Varyings o;
                VertexPositionInputs p = GetVertexPositionInputs(v.positionOS.xyz);
                o.positionCS = p.positionCS;
                o.positionWS = p.positionWS;
                o.normalWS = TransformObjectToWorldNormal(v.normalOS, false);   // zero normals stay zero
@PUSH@                o.uv = v.uv;
                return o;
            }

            half4 frag(Varyings i, bool front : SV_IsFrontFace) : SV_Target
            {
                float4 c = CustomField(i.uv, _TreeTime, CustomFres(i.normalWS, i.positionWS, front));
@OUT@
            }
            ENDHLSL
        }
@SHADOW@    }
}
";

        // masked / opaque: UE writes shadow depth for them (translucent materials do not)
        const string CM_SHADOW = @"
        Pass
        {
            Name ""ShadowCaster""
            Tags { ""LightMode"" = ""ShadowCaster"" }
            ZWrite On ZTest LEqual ColorMask 0 Cull Off
            HLSLPROGRAM
            #pragma vertex sv
            #pragma fragment sf
            #pragma target 4.5
            #include ""Packages/com.unity.render-pipelines.core/ShaderLibrary/CommonMaterial.hlsl""
            #include ""Packages/com.unity.render-pipelines.universal/ShaderLibrary/Shadows.hlsl""
            float3 _LightDirection;
            Varyings sv(Attributes v)
            {
                Varyings o;
                float3 ws = TransformObjectToWorld(v.positionOS.xyz);
                float3 nw = TransformObjectToWorldNormal(v.normalOS, false);
                o.normalWS = nw;
                o.positionWS = ws;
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
            half4 sf(Varyings i, bool front : SV_IsFrontFace) : SV_Target
            {
                float4 c = CustomField(i.uv, _TreeTime, CustomFres(i.normalWS, i.positionWS, front));
                clip(c.a - 0.33);
                return 0;
            }
            ENDHLSL
        }
";

        // UE wiring: emissive = rgb; additive leaves the opacity pin open, alpha connects opacity, masked / opaque
        // connect the opacity mask (clip value 0.33). Lit adds base colour, roughness and metallic: a masked surface
        // is shaded by the deferred renderer (URP PBR here, as the generated props), a translucent one through the
        // non-directional lighting volume (UeTranslucentLighting, as the lit tree master).
        const string CM_PBR = @"                clip(c.a - 0.33);
                float n2 = dot(i.normalWS, i.normalWS);
                float3 N = n2 < 1e-12 ? float3(0, 1, 0) : i.normalWS * rsqrt(n2) * (front ? 1.0 : -1.0);
                InputData inp = (InputData)0;
                inp.positionWS = i.positionWS;
                inp.normalWS = N;
                inp.viewDirectionWS = normalize(_WorldSpaceCameraPos - i.positionWS);
                inp.shadowCoord = TransformWorldToShadowCoord(i.positionWS);
                inp.bakedGI = SampleSH(N);
                inp.shadowMask = half4(1, 1, 1, 1);
                SurfaceData s = (SurfaceData)0;
                s.albedo = @BASE@;
                s.metallic = @METAL@;
                s.smoothness = 1.0 - @ROUGH@;
                s.occlusion = 1.0;
                s.emission = c.rgb;
                s.alpha = 1.0;
                return half4(UniversalFragmentPBR(inp, s).rgb, 1);";

        /// <summary>The material that replaces the element's mesh / strip materials. Throws CustomFailed.</summary>
        /// gen: program cards. UE adds the card variables to the mesh material: idx, life0 and life1 are parameters of
        /// each card's material instance, col0 / col1 are color / color_to, and the code is preceded by GEN_PREAMBLE.
        const string GEN_PREAMBLE = "float prog = saturate((TreeTime - life0) / max(life1 - life0, 1e-3)); "
                                  + "float3 col = lerp(col0.rgb, col1.rgb, prog); float a = op;\n";

        /// sheet: a strip or a flat shape (one layer of faces), for refraction.
        MatSpec CustomMeshMat(Dictionary<string, object> element, Dictionary<string, object> cm, bool flatPrim, bool gen = false, bool sheet = false)
        {
            string eid = Py.S(element, "id");
            var c = CmRead(eid, cm);
            var m = new MatSpec { name = "M_cm_" + eid, kind = MatKind.Custom };
            var props = new StringBuilder();
            string decl = CmSlots(eid, cm, m, props);
            string user = Py.S(cm, "hlsl") ?? "";
            if (gen)
            {
                var ap = Py.D(Py.Get(Py.D(Py.Get(Py.D(Py.L(Py.Get(element, "carriers")).FirstOrDefault()), "appearance")), "params"));
                object c0 = Py.Get(ap, "color") ?? "#ffffff", c1 = Py.Get(ap, "color_to") ?? c0;
                decl += "            float _CmIdx, _CmLife0, _CmLife1;\n";
                user = $"float idx = _CmIdx; float life0 = _CmLife0; float life1 = _CmLife1; float3 col0 = {CmV3(CmHex(c0))}; "
                     + $"float3 col1 = {CmV3(CmHex(c1))};\n" + GEN_PREAMBLE + user;
            }
            string mask = null;
            // a surface-effect shell (ext.overlay_shells): UE seeds its mask with .../overlay_mask
            string maskSeed = Py.S(Py.D(Py.Get(Py.D(Py.Get(element, "_ext")), "shell")), "mask_seed") ?? "custom_mask";
            if (Py.Truthy(Py.Get(cm, "mask")))
            {
                string r = assets.ResolveTextureRef(Convert.ToString(Py.Get(cm, "mask"), CultureInfo.InvariantCulture), $"{tag}/{eid}/{maskSeed}", null);
                // UE looks the mask up from the data root only: the stand-in of a class the bank does not have, and a bare
                // file name, are not found there, and the material then runs without a mask
                mask = r != null ? assets.RepoPath(r) : null;
                if (mask != null && !File.Exists(mask))
                {
                    mask = null;
                    Degrade(eid, $"custom_material.mask {Py.Get(cm, "mask")} was not found: the material runs without a mask (as in UE)");
                }
            }
            if (mask != null) m.textures["MaskTex"] = mask;
            var env = Py.D(Py.Get(Py.D(Py.Get(element, "phase")), "envelope"));
            double G(string k) => Py.F(env, k, 0.0);
            double dur = G("appearance") + G("climax") + G("sustain") + G("dissipation");
            if (dur == 0.0) dur = 3.0;
            double ain = Math.Min(Math.Max((G("appearance") + G("climax")) / dur, 0.02), 0.5);
            double aout = Math.Min(Math.Max(G("dissipation") / dur, 0.02), 0.5);
            string blendRaw = Py.S(cm, "blend", "additive") ?? "additive";
            string blend = blendRaw == "masked" || blendRaw == "opaque" ? "solid" : blendRaw == "additive" ? "additive" : "alpha";
            bool lit = Py.S(cm, "lighting", "unlit") == "lit";
            bool disc = Py.Has(cm, "disc_edge") ? Py.Truthy(Py.Get(cm, "disc_edge")) : flatPrim;
            string basec = CmV3(CmHex(Py.Get(cm, "base_color") ?? Py.Get(cm, "emissive") ?? "#808080"));
            double rough = Py.F(cm, "roughness", 0.5), metal = Py.F(cm, "metallic", 0.0);
            string outp;
            if (lit && blend == "solid")
                outp = CM_PBR.Replace("@BASE@", basec).Replace("@METAL@", CmF(metal)).Replace("@ROUGH@", CmF(rough));
            else
            {
                string rgb = lit ? $"UeTranslucentLighting(i.positionWS) * {basec} * {CmF(1.0 - metal)} + c.rgb" : "c.rgb";
                outp = blend == "solid" ? $"                clip(c.a - 0.33);\n                return half4({rgb}, 1);"
                     : blend == "additive" ? $"                return half4({rgb}, 0);"
                     : $"                return half4({rgb}, c.a);";
            }
            double pushCm = Py.F(cm, "push_cm", 0.0);
            object refrRaw = Py.Get(cm, "refraction");
            bool refract = refrRaw != null && !(refrRaw is bool) && Py.F(cm, "refraction", -1.0) >= 0.0 && blend == "alpha";   // UE: only an alpha-blended material refracts
            if (refract && lit) { Degrade(eid, "custom_material.refraction on a lit material is not implemented in the Unity executor"); refract = false; }
            if (refract)
            {
                string rw = CM_REFRACT_W.Replace("@U@", "i.uv.x").Replace("@V@", "i.uv.y");
                if (!sheet) rw += " + " + CM_REFRACT_W.Replace("@U@", "(1.0 - i.uv.x)").Replace("@V@", "i.uv.y");
                outp = CM_REFRACT.Replace("@RS@", CmF(Py.F(cm, "refraction", 0.0))).Replace("@RK@", CmF(REFR_SCALE))
                    .Replace("@RSX@", CmF(REFR_SIGN_X)).Replace("@RSY@", CmF(REFR_SIGN_Y)).Replace("@RW@", rw)
                    .Replace("@LENS@", sheet ? "1.0" : "0.0").Replace("@RO@", sheet ? "ra" : "1.0 - (1.0 - ra) * (1.0 - ra)");
                props.Append("        _UeRefract(\"Refract\", Float) = 1\n");
                decl += "            TEXTURE2D(_UeSceneColor); SAMPLER(sampler_UeSceneColor);\n";
            }
            var rep = new Dictionary<string, string> {
                ["@EID@"] = CmSafe(eid), ["@NAME@"] = CmSafe(effectId) + "_" + CmSafe(eid), ["@PROPS@"] = props.ToString(), ["@DECL@"] = decl,
                ["@INC@"] = CM_INCLUDES, ["@RTYPE@"] = blend == "solid" ? "TransparentCutout" : "Transparent",
                ["@QUEUE@"] = blend == "solid" ? "AlphaTest" : "Transparent",
                ["@SRC@"] = blend == "alpha" && !refract ? "SrcAlpha" : "One", ["@DST@"] = blend == "alpha" ? "OneMinusSrcAlpha" : blend == "additive" ? "One" : "Zero",
                ["@ZW@"] = blend == "solid" ? "On" : "Off", ["@FP@"] = CmF(c.fp), ["@CULL@"] = refract && !sheet ? "Back" : "Off",
                ["@START@"] = CmF(G("start")), ["@DUR@"] = CmF(Math.Max(dur, 1e-3)), ["@AIN@"] = CmF(ain), ["@AOUT@"] = CmF(aout),
                ["@SU@"] = CmF(c.su), ["@SV@"] = CmF(c.sv),
                ["@MASK@"] = mask != null ? "Texture2DSample(MaskTex, MaskTexSampler, uv).r" : "1.0",
                ["@EM@"] = CmV3(c.em), ["@EI@"] = CmF(c.ei), ["@FC@"] = CmV3(c.fc), ["@FI@"] = CmF(c.fi), ["@OP@"] = CmF(c.op),
                ["@ADD@"] = blend == "additive" ? "1.0" : "0.0", ["@DISC@"] = disc ? "1.0" : "0.0",
                ["@OUT@"] = outp, ["@FIN@"] = CM_FINITE, ["@SHADOW@"] = blend == "solid" ? CM_SHADOW : "",
                // UE push_cm: world position offset = the world vertex normal x push_cm (a mesh without normals does not move)
                ["@PUSH@"] = pushCm == 0.0 ? "" :
                    "                float pn2 = dot(o.normalWS, o.normalWS);\n"
                    + $"                if (pn2 > 1e-12) {{ o.positionWS += o.normalWS * rsqrt(pn2) * {CmF(pushCm * 0.01)}; o.positionCS = TransformWorldToHClip(o.positionWS); }}\n" };

            string src = CM_MESH;
            foreach (var kv in rep) src = src.Replace(kv.Key, kv.Value);
            // last, so that nothing in the tree's code is taken for a placeholder
            m.shaderSource = src.Replace("@USER@", CmIndent(user, "                    "));
            m.master = blend;
            m.element = eid;
            return m;
        }

        // ------------------------------------------------------------------ billboards
        // Replaces the output of the card master's pixel code (CARD_CUSTOM_HLSL replaces its return in UE).
        static readonly Regex CM_CARD_END = new Regex(
            @"float3\s+emissive\s*=\s*col\s*\*\s*pulse\s*\*\s*_Intensity;\s*float\s+opacity\s*=\s*saturate\(a\)\s*\*\s*UeSoftFade\(i\.positionCS\);");

        const string CM_CARD = @"// CUSTOM_CARD (agent_ext.py CARD_CUSTOM_HLSL): the custom material takes over the card output
                float4 cmOut;
                {
                    float2 uv = frac(uvA + float2(@SU@, @SV@) * TreeTime);   // uvA: the card's uv after uv_scroll / distortion
                    float m = shape;
                    float env = cf;
                    float Fres = pow(saturate(r * 2.0), @FP@);
                    float3 em = lerp(col, @EM@, @HASEM@) * @EI@ + @FC@ * @FI@ * Fres;
                    float op = saturate(@OP@ * a + @FI@ * Fres * 0.5 * a);
                    {   // the tree's hlsl, in a scope of its own
@USER@
                    }
                    em = UeFinite(em); op = UeNotNaN(op);
                    cmOut = float4(em, saturate(op));
                }
                float3 emissive = cmOut.rgb * _Intensity;
                float opacity = cmOut.a * UeSoftFade(i.positionCS);";   // UE: the opacity goes through DepthFade here too

        /// <summary>Turns the card material of a billboard element into its custom version. Throws CustomFailed.</summary>
        void CustomCardMat(MatSpec mat, string eid, Dictionary<string, object> cm)
        {
            if (PointsShaderSource == null) throw new CustomFailed("the card master source is not loaded");
            var c = CmRead(eid, cm);
            string src = PointsShaderSource;
            const string title = "Shader \"VFXGen/UEParity/Points\"", inc = "#include \"UeParityCommon.hlsl\"";
            const string tex = "TEXTURE2D(_LUTTex); SAMPLER(sampler_LUTTex);", propsOpen = "Properties";
            if (CM_CARD_END.Matches(src).Count != 1 || !src.Contains(title) || !src.Contains(inc) || !src.Contains(tex))
                throw new CustomFailed("the card master changed: custom materials have to follow it");
            var props = new StringBuilder();
            var before = new Dictionary<string, string>(mat.textures);
            string decl;
            try { decl = CmSlots(eid, cm, mat, props); }
            catch (CustomFailed) { mat.textures.Clear(); foreach (var kv in before) mat.textures[kv.Key] = kv.Value; throw; }
            string tail = CM_CARD.Replace("@SU@", CmF(c.su)).Replace("@SV@", CmF(c.sv)).Replace("@FP@", CmF(Math.Max(c.fp, 0.5)))
                .Replace("@EM@", CmV3(c.em)).Replace("@HASEM@", c.hasEm ? "1.0" : "0.0").Replace("@EI@", CmF(c.ei))
                .Replace("@FC@", CmV3(c.fc)).Replace("@FI@", CmF(c.fi)).Replace("@OP@", CmF(c.op));
            tail = tail.Replace("@USER@", CmIndent(Py.S(cm, "hlsl") ?? "", "                        "));
            src = src.Replace(title, $"Shader \"Hidden/VFXGen/UEParity/Custom/Points_{CmSafe(effectId)}_{CmSafe(eid)}\"")
                     .Replace(inc, $"#include \"{CM_INCLUDES}UeParityCommon.hlsl\"")
                     .Replace(tex, tex + "\n" + decl + CM_FINITE
                                   + "            #define Texture2DSample(T, S, UV) SAMPLE_TEXTURE2D(T, S, UV)\n"
                                   + "            #define Texture2DSampleLevel(T, S, UV, L) SAMPLE_TEXTURE2D_LOD(T, S, UV, L)\n"
                                   + "            #define Texture2DSampleBias(T, S, UV, B) SAMPLE_TEXTURE2D_BIAS(T, S, UV, B)");
            int pi = src.IndexOf(propsOpen, StringComparison.Ordinal);
            int brace = pi >= 0 ? src.IndexOf('{', pi) : -1;
            if (brace >= 0 && props.Length > 0) src = src.Insert(brace + 1, "\n" + props);
            mat.shaderSource = CM_CARD_END.Replace(src, _ => tail, 1);
            mat.element = eid;
        }

        // ------------------------------------------------------------------ after the element is placed
        /// <summary>
        /// UE swaps the material on every StaticMesh of the element once it is placed (apply_material); cards took
        /// theirs in PlaceCards. A material that cannot be built leaves the element on its default material.
        /// </summary>
        void ApplyCustomMaterial(Dictionary<string, object> element, Item item, Dictionary<string, object> record)
        {
            string eid = Py.S(element, "id");
            var cm = CustomSpecOf(element);
            if (cm == null) return;
            if (!CUSTOM_MATERIAL)
            {
                result.unityNotes.Add($"{eid}: custom_material is ignored: it needs --preset extended (as in UE, where the seed and holdout presets do not read it either)");
                return;
            }
            var carrier = Py.D(Py.L(Py.Get(element, "carriers")).FirstOrDefault());
            string car = Py.S(carrier, "topology");
            if (car == "billboard" && !item.genCards)
            {
                if (!record.ContainsKey("custom_material"))
                    Degrade(eid, $"custom_material is not used: this billboard element became {Py.S(record, "made") ?? "-"}, and custom materials only go on point-cloud cards");
                return;
            }
            var acts = new List<ActorSpec> { item.actor };
            acts.AddRange(item.extras);
            acts = acts.Where(a => a != null && a.mesh != null && a.mat != null
                                   && (a.mat.kind == MatKind.Tree || a.mat.kind == MatKind.AssetLit)).ToList();
            if (acts.Count == 0)
            {
                Degrade(eid, "custom_material only goes on meshes, strips and cards: this element placed no mesh whose material can be replaced");
                return;
            }
            try
            {
                string prim = (Py.S(Py.D(Py.Get(carrier, "params")), "primitive") ?? "").ToLowerInvariant();
                var mat = CustomMeshMat(element, cm, car == "mesh" && FLAT_PRIMS.Contains(prim), item.genCards, car != "mesh" || REFR_SHEETS.Contains(prim));
                if (mat.shaderSource.Contains("_UeSceneColor") && acts.All(a => a.mesh.data != null && (a.mesh.data.nrm == null || a.mesh.data.nrm.Count != a.mesh.data.pos.Count)))
                    Degrade(eid, "custom_material.refraction does not move the background on this shape: UE builds it without normals and its refraction offset is undefined there (as in UE)");
                foreach (var a in acts) { mat.fallbacks[a] = a.mat; a.mat = mat; if (mat.master == "solid") a.castShadow = true; }
                record["custom_material"] = $"custom material {mat.name}: blend={Py.S(cm, "blend", "additive")} lighting={Py.S(cm, "lighting", "unlit")}"
                    + $" mask={(mat.textures.ContainsKey("MaskTex") ? "yes" : "no")}{(Py.Truthy(Py.Get(cm, "hlsl")) ? " +hlsl" : "")}, {acts.Count} meshes";
                result.customMaterials.Add(eid);
            }
            catch (CustomFailed ex) { Degrade(eid, $"{ex.Message}; the element keeps its default material"); }
        }
    }
}
