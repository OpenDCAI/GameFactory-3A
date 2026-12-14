using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Rendering.Universal;
using VFXGen.Modules;

namespace VFXGen.UEParity
{
    /// <summary>
    /// Bench stage + screen layer for the UE-parity renderer (off unless UeParityRenderer gets -stageSpec DIR and
    /// DIR/&lt;tree id&gt;.stage.json exists). Mirrors what the UE bench adds around the executor's sequence:
    ///   pillars  = bench_lib.add_pillars (post-processing items: four 40x40x200 cm grey boxes 3 m behind the subject)
    ///   props    = bench_lib.add_props boxes (stage_props; M_PropGray linear 0.18, roughness 0.85). target_dummy and the
    ///              standard character are injected into the tree copy by the caller (same as the UE pipeline).
    ///   screen   = tree_compile_b.apply_screen_layer: camera PostProcessSettings tracks (saturation / contrast / gain /
    ///              offset / vignette / bloom / fringe), focal-length punch, PerlinNoise camera shake, and the
    ///              M_PP_Screen_v4 / M_PP_Style_v2 after-tonemapping materials (ParityScreen.shader). The per-frame
    ///              tables are computed by the caller (executor_unity/run_trees.py, which takes them from the Godot port of
    ///              apply_screen_layer's numeric part) and read here.
    /// </summary>
    public sealed class ParityStage
    {
        const int NF = 90;
        Dictionary<string, object> spec, screen;
        readonly Dictionary<string, float[]> tracks = new Dictionary<string, float[]>();
        float[] bloomT, punchT;
        readonly List<double[]> shakes = new List<double[]>();
        bool needPP, needStyle, needDepth;
        int frameLag;
        float debug;
        Camera cam;
        Vector3 camPos0; Quaternion camRot0; float fov0;
        UePostChain post;
        Material mat, matUe, depthMat;
        public readonly List<string> notes = new List<string>();
        public bool HasScreen => screen != null;

        public static ParityStage Load(string dir, string id)
        {
            if (string.IsNullOrEmpty(dir)) return null;
            string p = Path.Combine(dir, id + ".stage.json");
            if (!File.Exists(p)) return null;
            var st = new ParityStage { spec = TreeJson.ParseObject(File.ReadAllText(p, Encoding.UTF8)) };
            st.screen = Py.Get(st.spec, "screen") as Dictionary<string, object>;
            if (st.screen != null)
            {
                foreach (var kv in Py.D(Py.Get(st.screen, "tracks"))) st.tracks[kv.Key] = Arr(kv.Value);
                st.bloomT = Py.Get(st.screen, "bloom") != null ? Arr(Py.Get(st.screen, "bloom")) : null;
                st.punchT = Py.Get(st.screen, "punch") != null ? Arr(Py.Get(st.screen, "punch")) : null;
                foreach (var s in Py.L(Py.Get(st.screen, "shakes"))) st.shakes.Add(Py.L(s).Select(x => Py.F(x)).ToArray());
                st.needPP = Py.Truthy(Py.Get(st.screen, "pp"));
                st.needStyle = Py.Truthy(Py.Get(st.screen, "style"));
                st.needDepth = Py.Truthy(Py.Get(st.screen, "needs_depth"));
                st.frameLag = (int)Py.F(st.screen, "frame_lag", 0);
                st.debug = (float)Py.F(st.screen, "debug", 0);
            }
            return st;
        }

        static float[] Arr(object o)
        {
            var l = Py.L(o);
            var a = new float[NF];
            for (int i = 0; i < NF; i++) a[i] = l.Count == 0 ? 0f : (float)Py.F(l[Math.Min(i, l.Count - 1)]);
            return a;
        }

        // ------------------------------------------------------------------ static stage (pillars, prop boxes)
        public void BuildStatic()
        {
            var root = new GameObject("parity_stage").transform;
            var pillars = Py.L(Py.Get(spec, "pillars"));
            if (pillars.Count > 0)
            {
                var m = GreyLit("M_BenchPillar", Py.Vec(Py.Get(spec, "pillar_color_lin")) ?? new[] { 0.8, 0.8, 0.8 },
                    Py.F(spec, "pillar_roughness", 0.5));
                var sc = Py.Vec(Py.Get(spec, "pillar_scale")) ?? new[] { 0.4, 0.4, 2.0 };
                int k = 0;
                foreach (var po in pillars)
                {
                    var c = Py.Vec(po);
                    Box(root, "bench_stage_pillar" + k++, new V3(c[0], c[1], c[2]), new V3(sc[0], sc[1], sc[2]), m);
                }
                notes.Add($"stage: {pillars.Count} 根后处理灰柱(bench_lib.add_pillars)");
            }
            var props = Py.L(Py.Get(spec, "props"));
            if (props.Count > 0)
            {
                double g = Py.F(spec, "prop_gray_lin", 0.18);
                var m = GreyLit("M_PropGray", new[] { g, g, g }, Py.F(spec, "prop_roughness", 0.85));
                foreach (var po in props)
                {
                    var p = Py.D(po);
                    var c = Py.Vec(Py.Get(p, "center_cm")); var s = Py.Vec(Py.Get(p, "size_cm"));
                    Box(root, "bench_stage_" + Py.S(p, "name"), new V3(c[0], c[1], c[2]), new V3(s[0] / 100.0, s[1] / 100.0, s[2] / 100.0), m);
                }
                notes.Add($"stage: 靶物 {string.Join("/", props.Select(x => Py.S(Py.D(x), "name")))}(bench_lib.add_props)");
            }
        }

        static Material GreyLit(string name, double[] lin, double rough)
        {
            var m = new Material(Shader.Find("Universal Render Pipeline/Lit")) { name = name };
            // linear albedo → sRGB colour property (the project is linear: SetColor values are sRGB, like UeStage's floor)
            m.SetColor("_BaseColor", new Color((float)lin[0], (float)lin[1], (float)lin[2]).gamma);
            m.SetFloat("_Smoothness", (float)(1.0 - rough));
            m.SetFloat("_Metallic", 0f);
            return m;
        }

        static void Box(Transform root, string name, V3 centerCm, V3 scaleUe, Material m)
        {
            var go = GameObject.CreatePrimitive(PrimitiveType.Cube);   // 1 m cube, pivot at centre = UE BasicShapes/Cube (100 cm)
            go.name = name;
            UnityEngine.Object.DestroyImmediate(go.GetComponent<Collider>());
            go.transform.SetParent(root, false);
            go.transform.position = UeUnityAssets.Pos(centerCm);
            go.transform.localScale = UeUnityAssets.Scale(scaleUe);
            var r = go.GetComponent<MeshRenderer>();
            r.sharedMaterial = m;
            r.shadowCastingMode = ShadowCastingMode.On;
            r.receiveShadows = true;
        }

        // ------------------------------------------------------------------ screen layer
        public void Attach(Camera camera, UePostChain chain)
        {
            cam = camera; post = chain;
            camPos0 = cam.transform.position; camRot0 = cam.transform.rotation; fov0 = cam.fieldOfView;
            if (screen == null) return;
            if (post == null) { notes.Add("screen: stage_calib urp_post 模式下画面层未接(只接了 UePostChain 路径)"); screen = null; return; }
            var sh = Shader.Find("VFXGen/UEParity/ParityScreen");
            if (sh == null) throw new InvalidOperationException("shader VFXGen/UEParity/ParityScreen not found");
            mat = new Material(sh);
            matUe = new Material(Shader.Find("VFXGen/UEParity/Post"));
            if (needDepth) depthMat = new Material(Shader.Find("VFXGen/UEParity/ParityDepth"));
            notes.Add($"screen: 画面层由 ParityStage 执行(调色轨 {string.Join(",", tracks.Keys.Where(IsCg))};后处理材质 " +
                      $"{(needPP ? "Screen" : "-")}/{(needStyle ? "Style" : "-")};bloom={(bloomT != null)} punch={(punchT != null)} shakes={shakes.Count})");
        }

        static bool IsCg(string k) => k == "SatK" || k.StartsWith("Off") || k.StartsWith("Gain") || k == "ContrastK" || k == "VigK" || k == "Fringe";

        float T(string k, int f, float def) => tracks.TryGetValue(k, out var a) ? a[f] : def;

        int Idx(int frame) => Mathf.Clamp(frame - frameLag, 0, NF - 1);

        /// <summary>Camera for this frame: focal-length punch and PerlinNoise shake (UE CameraShake on the CineCamera).</summary>
        public void BeginFrame(int frame)
        {
            if (screen == null || cam == null) return;
            int f = Idx(frame);
            cam.fieldOfView = punchT != null ? 2f * Mathf.Rad2Deg * Mathf.Atan(12f / (28f * (1f + punchT[f]))) : fov0;
            Vector3 pos = camPos0; Quaternion rot = camRot0;
            double ts = f / 30.0;
            foreach (var s in shakes)
            {
                int w0 = (int)s[0], w1 = (int)s[1];
                if (f < w0 || f >= w1) continue;
                double lt = ts - w0 / 30.0, dur = (w1 - w0) / 30.0, bw = 1.0;
                if (s[5] > 0) bw = Math.Min(bw, lt / s[5]);
                if (s[6] > 0) bw = Math.Min(bw, (dur - lt) / s[6]);
                bw = Math.Max(0.0, Math.Min(1.0, bw));
                double ph = lt * s[3], amp = s[2] / 100.0 * bw, rd = s[4] * bw;
                // UE PerlinNoise pattern: location X(fwd) / Y(right) amp, Z(up) 0.6 amp; rotation pitch / yaw rot, roll 0.3 rot
                var off = new Vector3((float)(Perlin(ph, 2) * amp), (float)(Perlin(ph, 3) * amp * 0.6), (float)(Perlin(ph, 1) * amp));
                pos += rot * off;
                rot = rot * Quaternion.AngleAxis((float)(Perlin(ph, 5) * rd), Vector3.up)
                          * Quaternion.AngleAxis((float)(-Perlin(ph, 4) * rd), Vector3.right)
                          * Quaternion.AngleAxis((float)(Perlin(ph, 6) * rd * 0.3), Vector3.forward);
            }
            cam.transform.SetPositionAndRotation(pos, rot);
        }

        static double Perlin(double x, int sd)
        {
            double i = Math.Floor(x), fx = x - i;
            double h0 = Math.Sin(i * 127.1 + sd * 311.7) * 43758.5453, h1 = Math.Sin((i + 1) * 127.1 + sd * 311.7) * 43758.5453;
            double g0 = (h0 - Math.Floor(h0)) * 2 - 1, g1 = (h1 - Math.Floor(h1)) * 2 - 1;
            double u = fx * fx * fx * (fx * (fx * 6 - 15) + 10);
            return 2.0 * (g0 * fx + (g1 * (fx - 1) - g0 * fx) * u);
        }

        /// <summary>UE SceneDepth for the Style material: re-render the opaque renderers of the current frame with
        /// ParityDepth (view-axis metres) into a float target; translucent renderers (effects) are skipped, sky = far.</summary>
        RenderTexture DepthPass(int w, int h)
        {
            var rt = RenderTexture.GetTemporary(new RenderTextureDescriptor(w, h, RenderTextureFormat.RFloat, 24) { sRGB = false, msaaSamples = 1 });
            rt.filterMode = FilterMode.Point;
            var saved = new List<(Renderer r, Material[] m, bool en)>();
            foreach (var r in UnityEngine.Object.FindObjectsOfType<Renderer>())
            {
                saved.Add((r, r.sharedMaterials, r.enabled));
                bool opaque = !(r is ParticleSystemRenderer) && !(r is TrailRenderer) && !(r is LineRenderer) &&
                              r.sharedMaterials.Length > 0 && r.sharedMaterials.All(m => m != null && m.renderQueue < 2500);
                if (!opaque) { r.enabled = false; continue; }
                r.sharedMaterials = Enumerable.Repeat(depthMat, r.sharedMaterials.Length).ToArray();
            }
            var tt = cam.targetTexture; var cf = cam.clearFlags; var bg = cam.backgroundColor;
            cam.targetTexture = rt; cam.clearFlags = CameraClearFlags.SolidColor; cam.backgroundColor = new Color(cam.farClipPlane, 0, 0, 1);
            cam.Render();
            cam.targetTexture = tt; cam.clearFlags = cf; cam.backgroundColor = bg;
            foreach (var (r, m, en) in saved) { r.sharedMaterials = m; r.enabled = en; }
            return rt;
        }

        static RenderTexture Tmp(int w, int h, RenderTextureFormat fmt = RenderTextureFormat.ARGBHalf)
        {
            var r = RenderTexture.GetTemporary(new RenderTextureDescriptor(w, h, fmt, 0) { sRGB = false });
            r.wrapMode = TextureWrapMode.Clamp;
            r.filterMode = FilterMode.Bilinear;
            return r;
        }

        /// <summary>= UePostChain.Apply (same bloom pyramid / passes) with the screen layer's grading in the tonemap
        /// pass, then the after-tonemapping materials. Identity tracks reproduce UePostChain.</summary>
        public void ApplyPost(int frame, RenderTexture hdr, RenderTexture dst)
        {
            int f = Idx(frame);
            int w = hdr.width, h = hdr.height;
            float flip = post.flipY ? 1f : 0f;
            matUe.SetFloat("_FlipY", flip);
            mat.SetFloat("_FlipY", flip);
            var pyr = new List<RenderTexture>();
            RenderTexture src = hdr;
            for (int k = 0; k < 6; k++)
            {
                var d = Tmp(Math.Max(1, w >> (k + 1)), Math.Max(1, h >> (k + 1)));
                Graphics.Blit(src, d, matUe, 1);
                pyr.Add(d);
                src = d;
            }
            var bloom = Tmp(w / 2, h / 2);
            var prev = RenderTexture.active;
            RenderTexture.active = bloom; GL.Clear(false, true, Color.clear); RenderTexture.active = prev;
            for (int i = 0; i < post.sizes.Length; i++)
            {
                float sigmaFull = post.sizes[i] * 0.01f * post.bloomSizeScale * w / 3f;
                int k = 0;
                while (k < 5 && sigmaFull / (1 << (k + 1)) > 6f) k++;
                var lvl = pyr[k];
                float sigma = sigmaFull / (1 << (k + 1));
                var a = Tmp(lvl.width, lvl.height); var b = Tmp(lvl.width, lvl.height);
                matUe.SetFloat("_Sigma", sigma);
                matUe.SetVector("_BlurDir", new Vector2(1, 0)); Graphics.Blit(lvl, a, matUe, 2);
                matUe.SetVector("_BlurDir", new Vector2(0, 1)); Graphics.Blit(a, b, matUe, 2);
                float t = post.tints[i] / 6f;
                matUe.SetVector("_Tint", new Vector4(t, t, t, 0));
                Graphics.Blit(b, bloom, matUe, 3);
                RenderTexture.ReleaseTemporary(a); RenderTexture.ReleaseTemporary(b);
            }
            // camera PostProcessSettings tracks (apply_screen_layer): BloomIntensity = 0.675 (1 + b) → calib x (1 + b);
            // VignetteIntensity track is absolute in UE units (default 0.4) → calib x VigK / 0.4
            mat.SetTexture("_BloomTex", bloom);
            mat.SetFloat("_BloomScale", post.bloomIntensity * (bloomT != null ? 1f + bloomT[f] : 1f));
            mat.SetFloat("_Exposure", Mathf.Pow(2f, post.exposureEv));
            mat.SetFloat("_VignetteIntensity", post.vignette * T("VigK", f, 0.4f) / 0.4f);
            mat.SetFloat("_Saturation", post.saturation);
            mat.SetFloat("_CCSat", T("SatK", f, 1f));
            mat.SetFloat("_CCContrast", T("ContrastK", f, 1f));
            mat.SetVector("_CCGain", new Vector4(T("GainR", f, 1f), T("GainG", f, 1f), T("GainB", f, 1f), 1f));
            mat.SetVector("_CCOffset", new Vector4(T("OffR", f, 0f), T("OffG", f, 0f), T("OffB", f, 0f), 0f));
            mat.SetFloat("_Fringe", T("Fringe", f, 0f));
            foreach (var kv in tracks) if (!IsCg(kv.Key)) mat.SetFloat(kv.Key, kv.Value[f]);
            mat.SetFloat("_UvTopIsOne", (float)Py.F(screen, "uv_top_is_one", 1.0));
            mat.SetFloat("_DebugDepth", debug);
            bool pp = needPP || debug > 1.5, st = needStyle || (debug > 0.5 && debug < 1.5);
            var desc = dst.descriptor; desc.depthBufferBits = 0; desc.msaaSamples = 1;
            RenderTexture ldr0 = pp || st ? RenderTexture.GetTemporary(desc) : dst;
            Graphics.Blit(hdr, ldr0, mat, 0);
            RenderTexture cur = ldr0;
            if (pp)
            {
                var o = st ? RenderTexture.GetTemporary(desc) : dst;
                Graphics.Blit(cur, o, mat, 1);
                if (cur != dst) RenderTexture.ReleaseTemporary(cur);
                cur = o;
            }
            if (st)
            {
                RenderTexture depthRt = needDepth ? DepthPass(w, h) : null;
                mat.SetFloat("_HasDepth", depthRt != null ? 1f : 0f);
                if (depthRt != null)
                {
                    mat.SetTexture("_ParityDepth", depthRt);
                    mat.SetFloat("_DepthFlip", (float)Py.F(screen, "depth_flip", 0.0));
                }
                Graphics.Blit(cur, dst, mat, 2);
                if (cur != dst) RenderTexture.ReleaseTemporary(cur);
                if (depthRt != null) RenderTexture.ReleaseTemporary(depthRt);
            }
            foreach (var r in pyr) RenderTexture.ReleaseTemporary(r);
            RenderTexture.ReleaseTemporary(bloom);
        }
    }
}
