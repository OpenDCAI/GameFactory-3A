using System;
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.Rendering;

namespace VFXGen.UEParity
{
    /// <summary>
    /// Instantiates a CompiledTree in the current Unity scene: one GameObject per UE actor (mesh +
    /// material instance or point light), then UeSequencer replays the level sequence frame by frame.
    /// </summary>
    public static class UeSceneBuilder
    {
        /// <summary>Unity point-light intensity per UE candela (calibrated with the stage sun).</summary>
        public static float PointLightPerCd = 1.0f;

        /// <summary>Compiles the source of a generated shader (custom materials): the shader, or null and why.
        /// Set by the editor host; shaders cannot be built from source in a player.</summary>
        public static Func<string, (Shader shader, string error)> ShaderFromSource;
        /// <summary>The generated shaders of the tree built last, by material.</summary>
        public static readonly Dictionary<MatSpec, Shader> CustomShaders = new Dictionary<MatSpec, Shader>();
        static readonly HashSet<MatSpec> CustomFailed = new HashSet<MatSpec>();

        /// <summary>True when the material's generated shader compiled. A failure is recorded once in
        /// ct.customErrors; the caller then uses the element's default material.</summary>
        static bool CustomShader(CompiledTree ct, MatSpec s)
        {
            if (CustomShaders.ContainsKey(s)) return true;
            if (CustomFailed.Contains(s)) return false;
            Shader sh = null;
            string err = "generated shaders need the Unity editor";
            if (ShaderFromSource != null)
            {
                try { (sh, err) = ShaderFromSource(s.shaderSource); }
                catch (Exception e) { sh = null; err = e.GetType().Name + ": " + e.Message; }
            }
            if (sh != null) { CustomShaders[s] = sh; return true; }
            CustomFailed.Add(s);
            ct.customErrors.Add($"{s.element}: the custom material's shader did not compile, the element keeps its default material ({err})");
            return false;
        }

        public static UeSequencer Build(UeAssets assets, CompiledTree ct, Transform parent, List<string> warnings)
        {
            var seq = new UeSequencer();
            CustomShaders.Clear();
            CustomFailed.Clear();
            var mats = new Dictionary<string, Material>();
            foreach (var a in ct.actors)
            {
                var go = new GameObject(a.element + "/" + a.name);
                go.transform.SetParent(parent, false);
                go.transform.position = UeUnityAssets.Pos(a.loc);
                go.transform.rotation = UeUnityAssets.Rotation(a.rot);
                go.transform.localScale = UeUnityAssets.Scale(a.scale);
                if (a.light != null)
                {
                    var l = go.AddComponent<Light>();
                    l.type = LightType.Point;
                    l.range = (float)(a.light.radiusCm * 0.01);
                    l.shadows = LightShadows.None;
                    // UE sets the colour as the linear value rgb / 255 (LinearColor). Unity linearises Light.color as
                    // sRGB, so it gets the gamma-encoded value, as the sun in UeStage does.
                    l.color = a.light.rgb != null
                        ? new Color(a.light.rgb[0] / 255f, a.light.rgb[1] / 255f, a.light.rgb[2] / 255f).gamma : Color.white;
                    l.intensity = 0f;
                    seq.Add(new UeSequencer.Track(go, a, l));
                    continue;
                }
                Mesh mesh = null;
                if (a.mesh.data != null) mesh = UeUnityAssets.Mesh(a.mesh.data);
                else if (a.mesh.exported != null) mesh = UeUnityAssets.Exported(assets, a.mesh.exported);
                else if (a.mesh.vatRef != null)
                {
                    var vat = UeVat.Build(assets, a, go, warnings);
                    if (vat != null) seq.AddTickable(vat);
                    seq.Add(new UeSequencer.Track(go, a, null));
                    continue;
                }
                if (mesh == null) { warnings.Add(a.element + ": mesh unavailable " + a.mesh.Describe); continue; }
                go.AddComponent<MeshFilter>().sharedMesh = mesh;
                var mr = go.AddComponent<MeshRenderer>();
                Material mat = null;
                if (a.mat != null && a.mat.shaderSource != null && !CustomShader(ct, a.mat))
                    a.mat = a.mat.kind == MatKind.Custom ? (a.mat.fallbacks.TryGetValue(a, out var fb) ? fb : null) : a.mat.fallback;
                if (a.mat != null && !mats.TryGetValue(a.mat.name + "|" + a.mat.kind, out mat))
                {
                    mat = CreateMaterial(assets, a.mat, warnings);
                    mats[a.mat.name + "|" + a.mat.kind] = mat;
                }
                if (mat != null)
                {
                    var arr = new Material[Math.Max(1, mesh.subMeshCount)];
                    for (int i = 0; i < arr.Length; i++) arr[i] = mat;
                    mr.sharedMaterials = arr;
                }
                // UE mesh components cast shadows by default and only translucent materials skip the shadow
                // depth pass: every masked tree master ("opaque") and every asset-lit prop casts, whatever
                // branch placed it (mesh particles, cards, ring stacks, …)
                bool casts = a.castShadow || (a.mat != null &&
                    ((a.mat.kind == MatKind.Tree && a.mat.master == "opaque") || a.mat.kind == MatKind.AssetLit
                     || (a.mat.kind == MatKind.Custom && a.mat.master == "solid")));
                mr.shadowCastingMode = casts ? ShadowCastingMode.On : ShadowCastingMode.Off;
                mr.receiveShadows = casts;
                if (a.sortPriority != null) mr.sortingOrder = a.sortPriority.Value;
                if (a.props != null)
                {
                    var block = new MaterialPropertyBlock();
                    foreach (var kv in a.props) block.SetFloat(kv.Key, (float)kv.Value);
                    mr.SetPropertyBlock(block);
                }
                seq.Add(new UeSequencer.Track(go, a, null));
            }
            return seq;
        }

        static void Blend(Material m, string mode)
        {
            switch (mode)
            {
                case "additive":
                    m.SetFloat("_SrcBlend", (float)BlendMode.One); m.SetFloat("_DstBlend", (float)BlendMode.One);
                    m.SetFloat("_ZWrite", 0); m.SetFloat("_Additive", 1); m.renderQueue = 3000;
                    break;
                case "opaque":
                    m.SetFloat("_SrcBlend", (float)BlendMode.One); m.SetFloat("_DstBlend", (float)BlendMode.Zero);
                    m.SetFloat("_ZWrite", 1); m.SetFloat("_Additive", 0); m.SetFloat("_Opaque", 1); m.renderQueue = 2450;
                    break;
                default:   // alpha / lit: UE BLEND_TRANSLUCENT
                    m.SetFloat("_SrcBlend", (float)BlendMode.SrcAlpha); m.SetFloat("_DstBlend", (float)BlendMode.OneMinusSrcAlpha);
                    m.SetFloat("_ZWrite", 0); m.SetFloat("_Additive", 0); m.renderQueue = 3000;
                    break;
            }
        }

        static Vector4 V(double[] v) => v == null ? Vector4.zero : new Vector4((float)v[0], (float)v[1], (float)v[2], 0f);

        public static Material CreateMaterial(UeAssets assets, MatSpec s, List<string> warnings)
        {
            Material m;
            switch (s.kind)
            {
                case MatKind.Tree:
                    m = new Material(Find("VFXGen/UEParity/TreeMaster")) { name = s.name };
                    m.SetTexture("_StructTex", UeUnityAssets.Texture(s.structTex));
                    m.SetTexture("_NoiseTex", UeUnityAssets.Texture(s.noiseTex));
                    m.SetTexture("_LUTTex", UeUnityAssets.Lut(assets, s.lut));
                    foreach (var kv in s.vec)
                        if (kv.Key.StartsWith("P")) m.SetVector("_" + kv.Key, V(kv.Value));
                    foreach (var k in new[] { "Intensity", "FresnelExp", "FresnelGain", "CapKill", "TexColor", "SolidLit" })
                        if (s.scalar.TryGetValue(k, out var x)) m.SetFloat("_" + k, (float)x);
                    if (s.vec.TryGetValue("CutoutCenter", out var cc))
                    {
                        m.SetFloat("_CutoutOn", 1f); m.SetVector("_CutoutCenter", V(cc));
                        m.SetFloat("_CutoutRadius", (float)s.scalar["CutoutRadius"]);
                        m.SetFloat("_CutoutSoftness", (float)s.scalar["CutoutSoftness"]);
                    }
                    m.SetFloat("_Lit", s.master == "lit" ? 1f : 0f);
                    Blend(m, s.master);
                    return m;
                case MatKind.Custom:
                    // generated shader (UeCustomMaterial.cs): blend, depth write and queue are in its source
                    m = new Material(CustomShaders[s]) { name = s.name };
                    foreach (var kv in s.textures) m.SetTexture(kv.Key, UeUnityAssets.Texture(kv.Value));
                    m.renderQueue = s.master == "solid" ? 2450 : 3000;
                    return m;
                case MatKind.Points:
                    m = new Material(s.shaderSource != null ? CustomShaders[s] : Find("VFXGen/UEParity/Points")) { name = s.name };
                    foreach (var kv in s.textures) m.SetTexture(kv.Key, UeUnityAssets.Texture(kv.Value));
                    m.SetTexture("_LUTTex", UeUnityAssets.Lut(assets, s.lut));
                    m.SetTexture("_StructTex", UeUnityAssets.Texture(s.structTex));
                    foreach (var kv in s.vec) m.SetVector("_" + kv.Key, V(kv.Value));
                    foreach (var kv in s.scalar) m.SetFloat("_" + kv.Key, (float)kv.Value);
                    Blend(m, s.master == "alpha" ? "alpha" : "additive");
                    return m;
                case MatKind.SixWay:
                    m = new Material(Find("VFXGen/UEParity/SixWay")) { name = s.name, renderQueue = 3000 };
                    m.SetTexture("_TexA", UeUnityAssets.Texture(s.texA, true));
                    m.SetTexture("_TexB", UeUnityAssets.Texture(s.texB, true));
                    foreach (var kv in s.vec) m.SetVector("_" + kv.Key, V(kv.Value));
                    return m;
                case MatKind.AssetLit:
                    return AssetMaterial(assets, s, warnings);
                case MatKind.Decal:
                    m = new Material(Find("VFXGen/UEParity/Decal")) { name = s.name };
                    m.SetTexture("_Mask", UeUnityAssets.Texture(s.structTex));
                    foreach (var kv in s.vec)
                        m.SetVector("_" + kv.Key, new Vector4((float)kv.Value[0], (float)kv.Value[1], (float)kv.Value[2], (float)kv.Value[3]));
                    return m;
            }
            warnings.Add(s.name + ": material kind " + s.kind + " has no Unity master");
            return null;
        }

        static Shader Find(string name)
        {
            var sh = Shader.Find(name);
            if (sh == null) throw new InvalidOperationException("shader not found: " + name);
            return sh;
        }

        /// <summary>keep_asset_material props: the GLB's own PBR material, as UE's Interchange import builds it.</summary>
        static Material AssetMaterial(UeAssets assets, MatSpec s, List<string> warnings)
        {
            var info = assets.GenMesh(s.assetRef);
            string glb = info != null ? System.IO.Path.Combine(assets.repoRoot, Py.S(info, "glb") ?? "") : null;
            var m = new Material(Find("Universal Render Pipeline/Lit")) { name = s.name };
            m.SetFloat("_Cull", 0f);   // glTF doubleSided
            m.SetFloat("_EnvironmentReflections", 0f);
            m.EnableKeyword("_ENVIRONMENTREFLECTIONS_OFF");
            if (glb == null || !System.IO.File.Exists(glb)) { warnings.Add(s.name + ": GLB missing"); return m; }
            UeUnityAssets.GlbMaterial(glb, out var bc, out var ms, out var metallic, out var smooth, out var factor);
            if (bc != null) { m.SetTexture("_BaseMap", bc); m.SetTexture("_MainTex", bc); }
            m.SetColor("_BaseColor", factor);
            if (ms != null)
            {
                m.SetTexture("_MetallicGlossMap", ms);
                m.EnableKeyword("_METALLICSPECGLOSSMAP");
                m.SetFloat("_Smoothness", 1f);
                m.SetFloat("_Metallic", 1f);
            }
            else { m.SetFloat("_Metallic", metallic); m.SetFloat("_Smoothness", smooth); }
            return m;
        }
    }

    /// <summary>Anything stepped by the tree clock besides transforms (VAT players).</summary>
    public interface IUeTickable { void Tick(float treeTime); }

    /// <summary>
    /// The level sequence: transform keys every 3 frames with linear interpolation, spawn windows,
    /// light intensity envelopes, and the MPC clock TreeTime = frame / 30.
    /// </summary>
    public sealed class UeSequencer
    {
        public sealed class Track
        {
            public readonly GameObject go;
            public readonly ActorSpec spec;
            public readonly Light light;
            public Track(GameObject go, ActorSpec spec, Light light) { this.go = go; this.spec = spec; this.light = light; }
        }

        readonly List<Track> tracks = new List<Track>();
        readonly List<IUeTickable> tickables = new List<IUeTickable>();
        public void Add(Track t) => tracks.Add(t);
        /// <summary>The tree plays a VAT bundle (UE's motion blur on its per-frame vertex jumps is rebuilt).</summary>
        public bool HasVat => tracks.Exists(t => t.spec.mesh != null && t.spec.mesh.vatRef != null);
        public void AddTickable(IUeTickable t) => tickables.Add(t);
        public int Count => tracks.Count;

        public void SetFrame(int frame)
        {
            float t = frame / (float)UeCompiler.FPS;
            Shader.SetGlobalFloat("_TreeTime", t);
            Shader.SetGlobalFloat("_UeVatBlur", 0f);
            foreach (var tr in tracks)
            {
                var a = tr.spec;
                bool alive = true;
                if (a.window != null)
                {
                    int f0 = Math.Max(0, (int)Math.Round(a.window[0] * UeCompiler.FPS, MidpointRounding.ToEven));
                    int f1 = Math.Min(UeCompiler.N_FRAMES, (int)Math.Round(a.window[1] * UeCompiler.FPS, MidpointRounding.ToEven));
                    if (f1 > f0) alive = frame >= f0 && frame < f1;
                }
                if (tr.light != null)
                {
                    var le = a.light;
                    int f0 = (int)Math.Round(le.start * UeCompiler.FPS, MidpointRounding.ToEven);
                    int f1 = Math.Min(UeCompiler.N_FRAMES, (int)Math.Round((le.start + le.total) * UeCompiler.FPS, MidpointRounding.ToEven));
                    bool on = f1 > f0 ? frame >= f0 && frame < f1 : true;
                    tr.light.enabled = on;
                    tr.light.intensity = on ? (float)(LightEnvelope(le, t) * UeSceneBuilder.PointLightPerCd) : 0f;
                    if (a.keys != null)                    // extended preset: element-level motion moves the light
                    {
                        double lk = frame / (double)Math.Max(a.keyStep, 1);
                        int l0 = Math.Min((int)Math.Floor(lk), a.keys.Length - 1), l1 = Math.Min(l0 + 1, a.keys.Length - 1);
                        double lw = lk - l0;
                        tr.go.transform.position = UeUnityAssets.Pos(new V3(a.keys[l0][0] + (a.keys[l1][0] - a.keys[l0][0]) * lw,
                            a.keys[l0][1] + (a.keys[l1][1] - a.keys[l0][1]) * lw, a.keys[l0][2] + (a.keys[l1][2] - a.keys[l0][2]) * lw));
                    }
                    continue;
                }
                if (tr.go.activeSelf != alive) tr.go.SetActive(alive);
                if (a.keys == null) continue;
                double fk = frame / (double)Math.Max(a.keyStep, 1);
                int k0 = Math.Min((int)Math.Floor(fk), a.keys.Length - 1), k1 = Math.Min(k0 + 1, a.keys.Length - 1);
                double w = fk - k0;
                var v = new double[9];
                for (int i = 0; i < 9; i++) v[i] = a.keys[k0][i] + (a.keys[k1][i] - a.keys[k0][i]) * w;
                tr.go.transform.position = UeUnityAssets.Pos(new V3(v[0], v[1], v[2]));
                tr.go.transform.rotation = UeUnityAssets.Rotation(new Rot(v[3], v[4], v[5]));
                tr.go.transform.localScale = UeUnityAssets.Scale(new V3(v[6], v[7], v[8]));
            }
            foreach (var tk in tickables) tk.Tick(t);
        }

        /// <summary>add_light_intensity_keys: 0 → peak over appearance, hold, → 0 over dissipation (flat-tangent keys).</summary>
        static double LightEnvelope(LightSpec le, double t)
        {
            double fps = UeCompiler.FPS;
            double st = le.start, app = Math.Max(le.appearance, 1.0 / fps), tot = Math.Max(le.total, app + 1.0 / fps);
            double dis = Math.Min(Math.Max(le.dissipation, 1.0 / fps), tot - app);
            var keys = new List<(double t, double v)>();
            var seen = new HashSet<int>();
            foreach (var (kt, kv) in new[] { (0.0, 0.0), (st, 0.0), (st + app, le.peak), (st + tot - dis, le.peak), (st + tot, 0.0) })
            {
                int f = (int)Math.Round(kt * fps, MidpointRounding.ToEven);
                if (seen.Contains(f) || f > UeCompiler.N_FRAMES) continue;
                seen.Add(f);
                keys.Add((f / fps, kv));
            }
            if (t <= keys[0].t) return keys[0].v;
            for (int i = 0; i + 1 < keys.Count; i++)
                if (t <= keys[i + 1].t)
                {
                    double u = (t - keys[i].t) / Math.Max(keys[i + 1].t - keys[i].t, 1e-9);
                    u = u * u * (3 - 2 * u);
                    return keys[i].v + (keys[i + 1].v - keys[i].v) * u;
                }
            return keys[keys.Count - 1].v;
        }
    }
}
