using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;

namespace VFXGen.UEParity
{
    /// <summary>
    /// Port of the UE executor (executor_ue/engine/ue_render/tree_compile_b.py) as of 2026-09-23, with
    /// EXEC_V2=1 and ALPHA_CARD_LIFT=4; later compiler changes are ported one by one (see the features below).
    /// It turns a schema 4.3 tree into UE-space actors, material instances and transform keys; the
    /// Unity layer (UeSceneBuilder) only instantiates what this decides. Kept free of UnityEngine so
    /// the dotnet harness can diff every actor and parameter against the UE compile reports.
    /// </summary>
    public sealed partial class UeCompiler
    {
        public const int FPS = 30, N_FRAMES = 90;
        public const double WORLD_SCALE_CM = 100.0;
        const bool EXEC_V2 = true, CARD_V2 = true;
        const double ALPHA_CARD_LIFT = 4.0;

        // ---- uncommitted 09-29..10-01 switches (env-gated in tree_compile_b.py; the D-syn batches 10/11 ran with
        // VFX_CARD_ENV_END=1 VFX_PARTICLE_LOOK=1 VFX_NIAGARA=1, the guard re-renders also VFX_FRESNEL_MASK=1).
        // All off = the d0 compiler state.
        public bool CARD_ENV_END, PARTICLE_LOOK, NIAGARA_CARRIER, FRESNEL_MASK;
        const bool CARD_MELT = false, NIAGARA_SHAPE = false;
        /// <summary>"dsyn" = the D-syn batch switches; FRESNEL_MASK also follows the report (masters named *_fm).</summary>
        public void SetFlags(string flags)
        {
            var f = new HashSet<string>((flags ?? "").ToLowerInvariant().Split(new[] { ',', '+', ' ' }, StringSplitOptions.RemoveEmptyEntries));
            bool d = f.Contains("dsyn");
            CARD_ENV_END = d || f.Contains("card_env_end"); PARTICLE_LOOK = d || f.Contains("particle_look");
            NIAGARA_CARRIER = d || f.Contains("niagara"); FRESNEL_MASK = f.Contains("fresnel_mask");
        }
        //                                               rot random, size jitter, life from, life to, slow spin
        static readonly Dictionary<string, double[]> LOOK_PROFILE = new Dictionary<string, double[]> {
            ["smoke"] = new[] { 1.00, 0.15, 0.70, 1.25, 0.20 }, ["fire"] = new[] { 0.06, 0.12, 0.85, 1.00, 0.00 },
            ["explosion"] = new[] { 1.00, 0.15, 0.70, 1.30, 0.10 } };
        static readonly Dictionary<string, double[]> FLOW_PROFILE = new Dictionary<string, double[]> {
            ["smoke"] = new[] { 7.0, 0.010, -0.35 }, ["fire"] = new[] { 4.0, 0.02, 0.55 }, ["explosion"] = new[] { 6.0, 0.01, -0.25 } };
        static readonly Dictionary<string, double[]> MELT_PROFILE = new Dictionary<string, double[]> {
            ["smoke"] = new[] { 0.30, 0.20 }, ["fire"] = new[] { 0.55, 0.14 }, ["explosion"] = new[] { 0.40, 0.16 } };
        static readonly HashSet<string> JITTER_TOPOS = new HashSet<string> { "sphere", "hemisphere", "cone", "cylinder", "arc_circle", "box", "single_placement", "torus" };
        static readonly Dictionary<string, string> LOOK_CLASS = new Dictionary<string, string> {
            ["smoke_wisp"] = "smoke", ["smoke_puff"] = "smoke", ["dust_cloud"] = "smoke", ["ash"] = "smoke",
            ["fire_flame"] = "fire", ["explosion"] = "explosion" };
        static readonly Dictionary<string, string> NIAGARA_SYS = new Dictionary<string, string> {
            ["fire"] = "NS_Fire", ["smoke"] = "NS_Chimney_Smoke", ["explosion"] = "NS_Explosion_Small" };
        static readonly HashSet<string> NIAGARA_SHAPE_TOPOS = new HashSet<string> { "arc_circle", "torus", "cylinder", "box", "sphere", "hemisphere" };
        static readonly HashSet<string> NIAGARA_SHAPED_MOTION = new HashSet<string> { "orbit", "vortex", "swirl", "spiral", "gather", "attract", "follow_path", "transform_curve" };

        /// <summary>card_look: card texture ref -> smoke / fire / explosion look (null when off or another class).</summary>
        string CardLook(string texRef)
        {
            if (!PARTICLE_LOOK || texRef == null) return null;
            var m = System.Text.RegularExpressions.Regex.Match(texRef, "^(?:bank|flip):([a-z_0-9]+)");
            string cls = m.Success ? m.Groups[1].Value : Path.GetFileName(Path.GetDirectoryName(texRef.Replace('\\', '/')) ?? "");
            return cls != null && LOOK_CLASS.TryGetValue(cls, out var l) ? l : null;
        }

        /// <summary>_spawn_jitter: per-life respawn range (UE cm) for volume emitters only.</summary>
        static double[] SpawnJitter(string topoT, Dictionary<string, object> tp)
        {
            if (!JITTER_TOPOS.Contains(topoT ?? "")) return new[] { 0.0, 0.0, 0.0 };
            double r = Py.F(tp, "radius", 0.3); if (r == 0) r = 0.3; r *= 100.0;
            if (topoT == "box") { var sz = Py.Vec(Py.Get(tp, "size")) ?? new[] { 0.5, 0.2, 0.5 }; return new[] { sz[0] * 50.0, sz[2] * 50.0, sz[1] * 50.0 }; }
            if (topoT == "single_placement") return new[] { 8.0, 8.0, 5.0 };
            if (topoT == "arc_circle") return new[] { r * 0.12, r * 0.12, 5.0 };
            double h = Py.F(tp, "height", 0.1); if (h == 0) h = 0.1; h *= 50.0;
            return new[] { r * 0.3, r * 0.3, Math.Max(h * 0.6, 4.0) };
        }

        static readonly Dictionary<string, string> PRIMITIVE_ALIAS = new Dictionary<string, string> {
            ["arc_ribbon"] = "arc", ["arc"] = "arc", ["crescent"] = "arc", ["star"] = "star", ["funnel"] = "funnel",
            ["torus"] = "torus", ["ring_mesh"] = "torus", ["hoop"] = "hoop", ["thin_ring"] = "hoop",
            ["facing_plane"] = "facing_quad", ["facing_disc"] = "facing_quad", ["facing_quad"] = "facing_quad",
            ["disc"] = "plane", ["disk"] = "plane", ["ring"] = "plane", ["quad"] = "plane", ["plane"] = "plane",
            ["hemisphere"] = "sphere", ["sphere"] = "sphere", ["ball"] = "sphere",
            ["box"] = "cube", ["cube"] = "cube", ["cylinder"] = "cylinder", ["cone"] = "cone",
            ["beam"] = "cylinder", ["pillar"] = "cylinder", ["column"] = "cylinder", ["asset_mesh"] = "sphere" };
        static readonly HashSet<string> FLAT_PRIMS = new HashSet<string> { "disc", "disk", "ring" };
        static readonly Dictionary<string, string> PRIMITIVES = new Dictionary<string, string> {
            ["sphere"] = "Sphere", ["cylinder"] = "Cylinder", ["plane"] = "Plane", ["cube"] = "Cube", ["cone"] = "Cone" };
        static readonly Dictionary<string, int> CURVE_MODES = new Dictionary<string, int> {
            ["ease_out"] = 0, ["constant"] = 1, ["linear_up"] = 2, ["linear_down"] = 3, ["ease_in"] = 4, ["pulse"] = 5, ["flicker"] = 6 };
        static readonly HashSet<string> LIT_LIGHTING = new HashSet<string> { "lit", "smoke_lit", "six_way", "wet_lit", "subsurface" };
        static readonly string[] TOPO_EXTRA = { "line", "spline_trajectory", "sequential", "stroke_set", "bundle", "ring_stack", "torus",
            "mesh_surface", "skinned_surface", "signed_distance_field", "depth_buffer", "point_cache_form" };
        static readonly Dictionary<string, string> TOPO_APPROX = new Dictionary<string, string> {
            ["mesh_surface"] = "近似:人台尺寸胶囊表面", ["skinned_surface"] = "近似:人台尺寸胶囊表面",
            ["signed_distance_field"] = "场类拓扑未实现,退成球内", ["depth_buffer"] = "场类拓扑未实现,退成球内",
            ["point_cache_form"] = "网格粒子上无点云资产,退成球内" };

        /// <summary>ASSET_BANK["vat_bundle"]: ref → radius_cm (null = the 60 cm default).</summary>
        static readonly Dictionary<string, double?> VAT_BANK = new Dictionary<string, double?> {
            ["goo_vat_local"] = null, ["goo_vat_metaball"] = 60.0, ["lava_flow_vat"] = 180.0, ["official_gooball_vat"] = 85.0 };

        readonly UeAssets assets;
        /// <summary>Compiler features added after 2026-09-23 (ported 09-24..09-26).</summary>
        /// <summary>DISC_EDGE (09-23 fill textures only, 09-24 every polar-off disc). With a UE report at hand
        /// the per-instance outcome is taken from it (the video was compiled by one of three compiler
        /// versions); without one (new trees) the latest rule applies.</summary>
        HashSet<string> compatDiscEdge;
        CompiledTree result;
        string effectId, tag;
        readonly Dictionary<string, List<double[]>> instances = new Dictionary<string, List<double[]>>();
        readonly List<string> elementDegrades = new List<string>();
        string currentElement;

        public UeCompiler(UeAssets assets) { this.assets = assets; }

        /// <summary>Compiler-version switches inferred from an existing UE compile report (when there is one),
        /// so a comparison render uses the same compiler semantics as the UE video it is compared with.</summary>
        public void ApplyCompat(Dictionary<string, object> report)
        {
            if (report == null) return;
            compatDiscEdge = new HashSet<string>();
            foreach (var eo in Py.L(Py.Get(report, "elements")))
                foreach (var kv in Py.D(Py.Get(Py.D(Py.Get(Py.D(eo), "resolved")), "materials")))
                {
                    var p7 = Py.L(Py.Get(Py.D(Py.Get(Py.D(kv.Value), "raw")), "P7"));
                    if (p7.Count >= 2 && Py.F(p7[1]) >= 0.5) compatDiscEdge.Add(kv.Key);
                    if ((Py.S(Py.D(kv.Value), "master") ?? "").EndsWith("_fm")) FRESNEL_MASK = true;   // guard re-renders
                }
        }

        void Degrade(string element, string what)
        {
            result.degraded.Add(element + ": " + what);
            elementDegrades.Add(what);
        }

        // ================================================================== parameters
        /// <summary>The M_VFX_Tree parameter block (DEFAULTS layout).</summary>
        sealed class TParams
        {
            public double[][] P = {
                new[] { 0.15, -0.35, 0.08 }, new[] { 0.0, 0.12, 0.30 }, new[] { 0.0, 3.0, 0.02 }, new[] { 0.35, 1.5, 1.8 },
                new[] { 0.0, 3.0, 0.0 }, new[] { 0.0, 0.0, 0.0 }, new[] { 0.0, 0.0, 0.0 }, new[] { 0.0, 0.0, 0.0 } };
            public double Intensity = 5.0, FresnelExp = 3.0, FresnelGain = 0.0, CapKill = 0.0, TexColor = 0.0;
            public double? SolidLit;
            public string NoisePng;
            public double[] CutoutCenter;
            public double CutoutRadius, CutoutSoftness;

            public TParams Clone()
            {
                var c = (TParams)MemberwiseClone();
                c.P = P.Select(v => (double[])v.Clone()).ToArray();
                return c;
            }
        }

        static int[] HexRgb(string h)
        {
            h = h.TrimStart('#');
            return new[] { Convert.ToInt32(h.Substring(0, 2), 16), Convert.ToInt32(h.Substring(2, 2), 16), Convert.ToInt32(h.Substring(4, 2), 16) };
        }

        static double EnvTotal(Dictionary<string, object> env) =>
            Py.F(env, "appearance", 0) + Py.F(env, "climax", 0) + Py.F(env, "sustain", 0) + Py.F(env, "dissipation", 0);

        /// <summary>technique_params: appearance chain → master parameters.</summary>
        TParams TechniqueParams(Dictionary<string, object> carrier, Dictionary<string, object> env, List<object> motion,
            string prim, out string structPng, out LutSpec lut, out List<string> unmapped)
        {
            var app = Py.D(Py.Get(carrier, "appearance"));
            var p = new TParams();
            double? fbFps = null;
            p.P[0][0] = p.P[0][1] = 0.0;
            p.P[1][1] = 0.05;
            string blend = Py.S(app, "blend", "additive");
            if (Py.S(carrier, "topology") == "mesh" && (blend == "opaque" || blend == "masked"))
            {
                p.P[0] = new[] { 0.0, 0.0, 0.0 }; p.P[1] = new[] { 0.0, 0.0, 0.02 }; p.P[3] = new[] { 0.0, 1.5, 1.0 };
                p.SolidLit = LIT_LIGHTING.Contains(Py.S(app, "lighting", "unlit")) ? 1.0 : 0.0;
            }
            structPng = "ink_shape.png";
            lut = new LutSpec { file = "lut_fire.png" };
            unmapped = new List<string>();
            var techs = Py.L(Py.Get(app, "techniques"));
            foreach (var to in techs)
            {
                var tech = Py.D(to);
                string name = Py.S(tech, "technique");
                var tp = Py.D(Py.Get(tech, "params"));
                switch (name)
                {
                    case "uv_scroll":
                        var sc = Py.L(Py.Get(tp, "scroll"));
                        p.P[0][0] = sc.Count >= 2 ? Py.F(sc[0]) : 0.15;
                        p.P[0][1] = sc.Count >= 2 ? Py.F(sc[1]) : -0.35;
                        if (Py.Has(tp, "noise_scale")) p.P[2][1] = Py.F(tp, "noise_scale", 3.0);
                        break;
                    case "dissolve":
                        p.P[1][1] = Py.F(tp, "amount", 0.30);
                        p.P[1][2] = Py.F(tp, "softness", 0.20);
                        if (Py.Truthy(Py.Get(tp, "texture"))) p.NoisePng = Py.S(tp, "texture");
                        break;
                    case "distortion": p.P[0][2] = Py.F(tp, "strength", 0.10); break;
                    case "polar_sweep":
                        if (Py.S(tp, "mode") == "off") { p.P[2][0] = 0.0; p.P[3][0] = 0.0; }
                        else p.P[2][0] = 1.0;
                        break;
                    case "posterize": p.P[1][0] = Py.F(tp, "steps", 4); break;
                    case "color_ramp":
                        if (Py.Has(tp, "lut")) lut = new LutSpec { file = Py.S(tp, "lut") };
                        break;
                    case "fresnel":
                        p.FresnelExp = Py.F(tp, "power", 3.0);
                        p.FresnelGain = Py.F(tp, "intensity", 1.0);
                        break;
                    case "noise_mask":
                        if (Py.Has(tp, "texture")) structPng = Py.S(tp, "texture");
                        if (Py.Has(tp, "sphere_cutout_radius_m"))
                        {
                            double radius = Py.F(tp, "sphere_cutout_radius_m", 0), softness = Py.F(tp, "sphere_cutout_softness_m", 0.08);
                            var center = Py.Vec(Py.Get(tp, "sphere_cutout_center_m"));
                            if (radius < 0 || softness <= 0 || center == null)
                                throw new ArgumentException("Sphere cutout needs nonnegative radius, positive softness, and vec3 center");
                            p.CutoutCenter = new[] { -center[2] * 100, center[0] * 100, center[1] * 100 };
                            p.CutoutRadius = radius * 100; p.CutoutSoftness = softness * 100;
                        }
                        if (Py.Truthy(Py.Get(tp, "as_color"))) { p.TexColor = 1.0; p.P[3][0] = 0.0; }
                        break;
                    case "flicker": p.P[5][2] = Py.F(tp, "rate", 10.0); break;
                    case "wetness":
                        double sm = Py.F(tp, "smoothness", 0.7);
                        p.FresnelExp = 2.0 + 6.0 * Math.Max(0.0, Math.Min(1.0, sm));
                        p.FresnelGain = Math.Max(p.FresnelGain, Py.F(tp, "rim", 0.35));
                        break;
                    case "flipbook":
                        var lay = (Py.S(tp, "layout", "8x8") ?? "8x8").ToLowerInvariant().Split('x');
                        if (lay.Length == 2 && int.TryParse(lay[0], out var lc) && int.TryParse(lay[1], out var lr))
                        { p.P[6][0] = lc; p.P[6][1] = lr; }
                        fbFps = Py.F(tp, "fps", 12.0);
                        break;
                    default: unmapped.Add(name); break;
                }
            }
            // colour pair → synthesised LUT: black → color (mid) → color_to (right)
            string color = null, colorTo = null;
            foreach (var to in techs)
            {
                var tp = Py.D(Py.Get(Py.D(to), "params"));
                if (color == null && Py.Has(tp, "color")) color = Py.S(tp, "color");
                if (colorTo == null && Py.Has(tp, "color_to")) colorTo = Py.S(tp, "color_to");
            }
            var shared = Py.D(Py.Get(app, "params"));
            if (color == null && Py.Has(shared, "color")) color = Py.S(shared, "color");
            if (colorTo == null && Py.Has(shared, "color_to")) colorTo = Py.S(shared, "color_to");
            if (color != null)
                lut = new LutSpec { c0 = new[] { 0, 0, 0 }, cMid = HexRgb(color), c1 = HexRgb(colorTo ?? color) };
            if (Py.Has(shared, "intensity")) p.Intensity = Py.F(shared, "intensity", 1.0) * 4.0;
            if (Py.Has(shared, "lut")) lut = new LutSpec { file = Py.S(shared, "lut") };
            if (Py.Has(shared, "structure")) structPng = Py.S(shared, "structure");
            if (Py.Get(app, "emissive") is Dictionary<string, object> emis)
                p.Intensity = Py.F(emis, "multiplier", 1.0) * 4.0;
            // envelope → clock
            double start = Py.F(env, "start", 0.0);
            double total = EnvTotal(env);
            if (total <= 0) total = N_FRAMES / (double)FPS;
            p.P[4][0] = start; p.P[4][1] = total;
            p.P[5][0] = total; p.P[5][1] = Py.F(env, "dissipation", 0.0);
            foreach (var mo in motion ?? new List<object>())
            {
                var m = Py.D(mo);
                if (Py.S(m, "technique") != "reveal_progress") continue;
                string mode = Py.S(Py.D(Py.Get(m, "params")), "mode", "appear");
                p.P[4][2] = (mode == "burst" || mode == "decay" || mode == "fade") ? 5.0 :
                            (mode == "dissolve" || mode == "disappear" || mode == "vanish") ? 2.0 :
                            (mode == "unroll" || mode == "sheet" || mode == "sweep") ? 4.0 : 1.0;
                if (p.P[4][2] != 5.0)
                {
                    double rise = Py.F(env, "appearance", 0.0) + Py.F(env, "climax", 0.0);
                    if (rise > 0) p.P[4][1] = rise;
                }
            }
            bool hasPolar = techs.Any(t => Py.S(Py.D(t), "technique") == "polar_sweep");
            if (prim != null && FLAT_PRIMS.Contains(prim) && !hasPolar) p.P[2][0] = 1.0;
            if (structPng != null && structPng.StartsWith("flip:"))
            {
                var g = assets.FlipGrid(structPng);
                if (g != null)
                {
                    p.P[6][0] = Py.F(g, "cols", 1); p.P[6][1] = Py.F(g, "rows", 1);
                    double fps = fbFps ?? Py.F(g, "fps_default", 12.0);
                    p.P[6][2] = Py.Truthy(Py.Get(g, "oneshot")) ? -Math.Abs(fps) : Math.Abs(fps);
                }
            }
            else if (fbFps != null && p.P[6][0] > 0) p.P[6][2] = fbFps.Value;
            if (EXEC_V2 && Py.S(carrier, "topology") == "mesh" && (blend == "opaque" || blend == "masked"))
            {
                var tn = Py.ByTechnique(techs);
                if (tn.TryGetValue("noise_mask", out var nm) && Py.Truthy(Py.Get(nm, "texture")) && !tn.ContainsKey("dissolve"))
                    p.P[1][1] = 0.25;
            }
            p.P[7] = new[] { EXEC_V2 ? (double)(CURVE_MODES.TryGetValue(Py.S(env, "curve", "ease_out") ?? "", out var cm) ? cm : 0) : 0.0, 0.0, 0.0 };
            // DISC_EDGE (09-24): a disc is a square plane; without polar sampling its corners show — crop to a disc
            if (EXEC_V2 && prim != null && FLAT_PRIMS.Contains(prim) && p.P[2][0] < 0.5) p.P[7][1] = 1.0;
            return p;
        }

        string PickMaster(Dictionary<string, object> appearance, string car)
        {
            string lighting = Py.S(appearance, "lighting", "unlit");
            string blend = Py.S(appearance, "blend", "additive");
            if ((blend == "opaque" || blend == "masked") && car == "mesh") return "opaque";
            if (LIT_LIGHTING.Contains(lighting)) return "lit";
            return blend == "additive" ? "additive" : "alpha";
        }

        /// <summary>make_mic.</summary>
        MatSpec MakeMic(string master, string name, TParams p, string structPng, LutSpec lut)
        {
            var m = new MatSpec { name = name, kind = MatKind.Tree, master = master, lut = lut };
            string st = assets.ResolveTextureRef(structPng, tag + "/" + name, null);
            m.structTex = assets.StructPath(st);
            m.noiseTex = Path.Combine(assets.NoiseDir, "common_distort.png");
            if (p.NoisePng != null)
            {
                string nz = assets.ResolveTextureRef(p.NoisePng, tag + "/" + name + "/noise", null);
                m.noiseTex = assets.StructPath(nz);
            }
            for (int i = 0; i < 8; i++) m.vec["P" + i] = (double[])p.P[i].Clone();
            if (compatDiscEdge != null) m.vec["P7"][1] = compatDiscEdge.Contains(name) ? 1.0 : 0.0;
            m.scalar["Intensity"] = p.Intensity; m.scalar["FresnelExp"] = p.FresnelExp; m.scalar["FresnelGain"] = p.FresnelGain;
            m.scalar["CapKill"] = p.CapKill; m.scalar["TexColor"] = p.TexColor;
            if (p.SolidLit != null) m.scalar["SolidLit"] = p.SolidLit.Value;
            if (p.CutoutCenter != null)
            {
                m.vec["CutoutCenter"] = p.CutoutCenter;
                m.scalar["CutoutRadius"] = p.CutoutRadius; m.scalar["CutoutSoftness"] = p.CutoutSoftness;
            }
            m.scalar["FresnelMask"] = FRESNEL_MASK ? 1.0 : 0.0;   // FRESNEL_MASK master (*_fm): rim light x field alpha
            return m;
        }

        /// <summary>make_points_mic.</summary>
        MatSpec MakePointsMic(string master, string name, LutSpec lut, double[] p4, double scatter, double[] p5, double[] p6,
            V3 gatherFrom, double intensity, double[] p7, string structPng, double[] p8, Dictionary<string, double[]> extra,
            string look = null, double[] spawnJitCm = null, bool moving = true)
        {
            var m = new MatSpec { name = name, kind = MatKind.Points, master = master, lut = lut };
            m.vec["P4"] = p4; m.vec["P5"] = p5; m.vec["P6"] = p6; m.vec["P7"] = p7 ?? new[] { 0.0, 1.0, 0.0 };
            m.vec["P8"] = p8 ?? new[] { 0.0, 0.0, 0.0 };
            m.vec["GatherFrom"] = new[] { gatherFrom.x, gatherFrom.y, gatherFrom.z };
            foreach (var k in new[] { "P9", "P10", "P11", "P12", "P13", "OrbitCenter", "P14", "P15" })
                m.vec[k] = new[] { 0.0, 0.0, 0.0 };
            if (extra != null) foreach (var kv in extra) m.vec[kv.Key] = kv.Value;
            m.scalar["Intensity"] = intensity;
            m.scalar["Scatter"] = scatter;
            double use = 0.0;
            if (structPng != null)
            {
                string sp = assets.ResolveTextureRef(structPng, tag + "/" + name, null);
                string src = assets.StructPath(sp);
                if (File.Exists(src))
                {
                    m.structTex = src;
                    use = assets.TexEdge(assets.Rel(src)) > 0.06 || (look != null && LOOK_PROFILE.ContainsKey(look)) ? 2.0 : 1.0;
                }
                else Degrade(currentElement, $"卡片贴图导入失败 {structPng}");
            }
            if (m.structTex == null) m.structTex = Path.Combine(assets.NoiseDir, "ink_shape.png");
            m.scalar["UseTex"] = use;
            // PARTICLE_LOOK / PARTICLE_SYSTEM / CARD_MELT block (master defaults when the look is off)
            m.vec["P16"] = new[] { 0.0, 0.0, 1.0 }; m.vec["P17"] = new[] { 1.0, 1.0, 0.0 };
            m.vec["P18"] = new[] { 0.0, 0.0, 0.0 }; m.vec["P19"] = new[] { 0.0, 0.0, 0.0 }; m.vec["P20"] = new[] { 1.0, 0.0, 0.0 };
            if (look != null && LOOK_PROFILE.TryGetValue(look, out var lp))
            {
                double cs = structPng != null && use > 0 ? assets.TexContentScale(assets.Rel(m.structTex)) : 1.0;
                m.vec["P16"] = new[] { lp[0], lp[1], cs }; m.vec["P17"] = new[] { lp[2], lp[3], lp[4] };
                if (CARD_MELT) m.vec["P20"] = new[] { MELT_PROFILE[look][0], MELT_PROFILE[look][1], 0.0 };
                m.vec["P18"] = spawnJitCm ?? new[] { 0.0, 0.0, 0.0 };
                m.vec["P19"] = moving ? (double[])FLOW_PROFILE[look].Clone() : new[] { 0.0, 0.0, 0.0 };
            }
            return m;
        }

        // ================================================================== camera
        double camDist = 420.0, camHeight = 230.0;
        V3 camTarget = new V3(0, 0, 80.0);

        void ApplyCameraParams(Dictionary<string, object> tree)
        {
            foreach (var po in Py.L(Py.Get(tree, "parameters")))
            {
                var pr = Py.D(po);
                string n = Py.S(pr, "name");
                if (n == "camera_distance_m") camDist = Py.F(Py.Get(pr, "value")) * 100.0;
                else if (n == "camera_height_m") camHeight = Py.F(Py.Get(pr, "value")) * 100.0;
                else if (n == "camera_target_m")
                {
                    var v = Py.Vec(Py.Get(pr, "value"));
                    if (v != null) camTarget = UeMath.UnityToUe(v);
                }
            }
        }

        // ================================================================== relations
        static List<Dictionary<string, object>> ParentsOf(Dictionary<string, object> element)
        {
            var outp = new List<Dictionary<string, object>>();
            foreach (var r in Py.L(Py.Get(element, "_rel_parents"))) outp.Add(Py.D(r));
            foreach (var ro in Py.L(Py.Get(element, "relations")))
            {
                var r = Py.D(ro);
                string t = Py.S(r, "type");
                if ((t == "spawns" || t == "samples") && Py.Truthy(Py.Get(r, "from")))
                    outp.Add(new Dictionary<string, object> { ["type"] = t, ["from"] = Py.Get(r, "from"), ["on"] = Py.Get(r, "on") });
            }
            return outp;
        }

        static List<Dictionary<string, object>> OrderByRelations(List<Dictionary<string, object>> elements)
        {
            var ids = new HashSet<string>(elements.Select(e => Py.S(e, "id")));
            var deps = new Dictionary<Dictionary<string, object>, HashSet<string>>();
            foreach (var e in elements)
                deps[e] = new HashSet<string>(ParentsOf(e).Where(r => (Py.S(r, "type") == "spawns" || Py.S(r, "type") == "samples")
                                                                     && ids.Contains(Py.S(r, "from"))).Select(r => Py.S(r, "from")));
            var outp = new List<Dictionary<string, object>>();
            var done = new HashSet<string>();
            var rest = new List<Dictionary<string, object>>(elements);
            while (rest.Count > 0)
            {
                var ready = rest.Where(e => deps[e].IsSubsetOf(done)).ToList();
                if (ready.Count == 0) { outp.AddRange(rest); break; }
                foreach (var e in ready) { outp.Add(e); done.Add(Py.S(e, "id")); }
                rest = rest.Where(e => !ready.Contains(e)).ToList();
            }
            return outp;
        }

        void RecordInstances(string eid, IEnumerable<double[]> pts)
        {
            var l = pts.Where(p => p != null).Select(p => new[] { p[0], p[1], p[2] }).ToList();
            if (l.Count > 0) instances[eid] = l;
        }

        List<double[]> RelationPoints(Dictionary<string, object> element, int want)
        {
            foreach (var r in ParentsOf(element))
            {
                string t = Py.S(r, "type");
                if (t != "spawns" && t != "samples") continue;
                if (!instances.TryGetValue(Py.S(r, "from") ?? "", out var pts) || pts.Count == 0) continue;
                var outp = new List<double[]>();
                for (int k = 0; k < Math.Max(want, 1); k++) outp.Add(pts[k % pts.Count]);
                string on = Py.S(r, "on");
                if (on == "death" || on == "collision" || on == "location")
                    Degrade(Py.S(element, "id"), $"relations.on={on} 只落实了位置,触发时序未实现(子按自身包络出现)");
                return outp;
            }
            return null;
        }

        // ================================================================== main
        public CompiledTree Compile(Dictionary<string, object> treeIn)
        {
            var tree = Py.Clone(treeIn);
            result = new CompiledTree();
            effectId = Py.S(tree, "effect_id");
            tag = effectId;
            result.effectId = effectId;
            instances.Clear();
            ApplyCameraParams(tree);
            var camLoc = new V3(camTarget.x + camDist, camTarget.y, camHeight);
            result.camLoc = camLoc; result.camTarget = camTarget;
            result.camRot = UeMath.FindLookAt(camLoc, camTarget);

            var elements = Py.L(Py.Get(tree, "elements")).Select(Py.D).ToList();
            var byId = new Dictionary<string, Dictionary<string, object>>();
            foreach (var e in elements) byId[Py.S(e, "id") ?? ""] = e;
            var bind = assets.BindList(effectId);
            foreach (var ro in Py.L(Py.Get(tree, "relations")))
            {
                var r = Py.D(ro);
                string type = Py.S(r, "type"), src = Py.S(r, "source"), tgtId = Py.S(r, "target");
                byId.TryGetValue(tgtId ?? "", out var tgt);
                bool bindable = EXEC_V2 && (type == "emits" || type == "spawns" || type == "samples") && src != null && byId.ContainsKey(src)
                                && Py.L(Py.Get(byId[src], "motion")).Any(m => Py.S(Py.D(m), "technique") == "orbit");
                bool bound = tgt != null && (bind.Contains(type + "|" + src + "|" + tgtId) || bindable);
                if (!bound) continue;
                if (!(Py.Get(tgt, "_rel_parents") is List<object> rp)) tgt["_rel_parents"] = rp = new List<object>();
                rp.Add(new Dictionary<string, object> { ["type"] = type == "emits" ? "spawns" : type, ["from"] = src, ["on"] = null });
                var pm = Py.ByTechnique(Py.Get(byId[src], "motion"));
                var cmSet = new HashSet<string>(Py.L(Py.Get(tgt, "motion")).Select(m => Py.S(Py.D(m), "technique")));
                if (pm.ContainsKey("orbit") && !cmSet.Contains("orbit"))
                {
                    var orbit = Py.L(Py.Get(byId[src], "motion")).Select(Py.D).Last(m => Py.S(m, "technique") == "orbit");
                    var mot = new List<object>(Py.L(Py.Get(tgt, "motion"))) { Py.Clone(orbit) };
                    tgt["motion"] = mot;
                    tgt["_orbit_trail"] = type == "emits";
                }
                else if (pm.ContainsKey("projectile_arc"))
                    Degrade(tgtId, $"父 {src} 走 projectile_arc,子元素不跟随轨迹(只落在父的起点)");
            }

            foreach (var element in OrderByRelations(elements))
            {
                currentElement = Py.S(element, "id");
                elementDegrades.Clear();
                var record = new Dictionary<string, object> { ["id"] = currentElement };
                if (Py.S(element, "kind") == "screen")
                {
                    // Screen layer: not placed in the scene, as in UE. run_trees.py turns it into the ParityStage spec
                    // (--preset holdout) and notes it as skipped otherwise.
                    record["made"] = "screen";
                    record["degraded"] = new List<object>();
                    result.elements.Add(record);
                    continue;
                }
                Item item = null;
                try { item = PlaceElement(element, record); }
                catch (Exception ex)
                {
                    Degrade(currentElement, ex.GetType().Name + ": " + ex.Message);
                    record["error"] = ex.ToString();
                }
                record["degraded"] = new List<object>(elementDegrades);
                result.elements.Add(record);
                if (item == null) continue;
                var acts = new List<ActorSpec> { item.actor };
                acts.AddRange(item.extras);
                int? sortP = null;
                var cp = Py.D(Py.Get(Py.D(Py.L(Py.Get(element, "carriers")).FirstOrDefault()), "params"));
                if (Py.Has(cp, "sort_priority") && Py.Get(cp, "sort_priority") != null) sortP = Py.I(cp, "sort_priority", 0);
                for (int k = 0; k < acts.Count; k++)
                {
                    var a = acts[k];
                    a.element = currentElement;
                    a.sortPriority = sortP;
                    List<object> mot = item.motion;
                    if (k > 0 && item.extraMotion != null && k - 1 < item.extraMotion.Count && item.extraMotion[k - 1] != null)
                        mot = item.extraMotion[k - 1];
                    a.motion = mot;
                    if (item.windows != null && k < item.windows.Count) a.window = item.windows[k];
                    a.rot = UeMath.Normalize(a.rot);
                    if (a.light == null) a.keys = TransformKeys(mot ?? new List<object>(), a.loc, a.scale.x, a.rot, a.scale);
                    result.actors.Add(a);
                }
            }
            if (result.actors.Count == 0) throw new InvalidOperationException(effectId + ": 没有任何元素落地");
            return result;
        }

        sealed class Item
        {
            public ActorSpec actor;
            public readonly List<ActorSpec> extras = new List<ActorSpec>();
            public List<object> motion = new List<object>();
            public List<List<object>> extraMotion;
            public List<double[]> windows;
        }

        // ================================================================== transform keys
        /// <summary>add_transform_keys: values every 3 frames (0..90), or null when there is no track.</summary>
        public static double[][] TransformKeys(List<object> motion, V3 baseLoc, double baseScale, Rot baseRot, V3 baseScaleVec)
        {
            double spin = 0.0, pulse = 0.0, driftDecay = 0.0;
            string spinAxis = "yaw";
            Dictionary<string, object> arc = null, grow = null, swing = null, orbit = null;
            double[] drift = null;
            foreach (var mo in motion)
            {
                var m = Py.D(mo);
                string t = Py.S(m, "technique");
                if (t == "orbit") orbit = Py.D(Py.Get(m, "params"));
                if (t == "transform_curve")
                {
                    var p = Py.D(Py.Get(m, "params"));
                    spin = Py.F(p, "spin", 0.0);
                    spinAxis = Py.Get(p, "spin_axis") != null ? Convert.ToString(Py.Get(p, "spin_axis"), System.Globalization.CultureInfo.InvariantCulture) : "yaw";
                    pulse = Py.F(p, "pulse", 0.0);
                    grow = Py.Get(p, "grow") as Dictionary<string, object>;
                    swing = Py.Get(p, "swing") as Dictionary<string, object>;
                    drift = Py.Vec(Py.Get(p, "drift"));
                    driftDecay = Py.F(p, "drift_decay", 0.0);
                }
                if (t == "projectile_arc") arc = Py.D(Py.Get(m, "params"));
            }
            if (spin == 0.0 && pulse == 0.0 && arc == null && grow == null && swing == null && drift == null && orbit == null)
                return null;
            bool hasOrb = orbit != null, vertical = false, face = false;
            double ocx = 0, ocy = 0, or = 0, oa0 = 0, ow = 0, bob = 0, inward = 0;
            if (hasOrb)
            {
                var c = Py.Vec(Py.Get(orbit, "center")) ?? new[] { 0.0, 0.0, 0.0 };
                V3 ccm = UeMath.UnityToUe(c);
                vertical = Py.S(orbit, "plane", "xz") == "xy";
                double odx = vertical ? baseLoc.y - ccm.y : baseLoc.x - ccm.x;
                double ody = vertical ? baseLoc.z - ccm.z : baseLoc.y - ccm.y;
                ocx = vertical ? ccm.y : ccm.x; ocy = vertical ? ccm.z : ccm.y;
                or = Math.Sqrt(odx * odx + ody * ody); oa0 = Math.Atan2(ody, odx);
                ow = 2.0 * Math.PI / Math.Max(Py.F(orbit, "period", 1.5), 0.05) * (Py.Truthy(Py.Get(orbit, "clockwise")) ? -1.0 : 1.0);
                bob = Py.F(orbit, "bob", 0.0) * 100.0;
                inward = Py.F(orbit, "inward", 0.0) * 100.0;
                face = Py.Truthy(Py.Get(orbit, "face_radial"));
            }
            V3? startLoc = null;
            if (arc != null && Py.Get(arc, "start") != null) startLoc = UeMath.UnityToUe(Py.Vec(Py.Get(arc, "start")));
            double flight = Py.F(arc, "duration", 1.2), lift = Py.F(arc, "arc_height", 0.0) * 100.0, delay = Py.F(arc, "delay", 0.0);
            var keys = new double[N_FRAMES / 3 + 1][];
            for (int f = 0, ki = 0; f <= N_FRAMES; f += 3, ki++)
            {
                double t = f / (double)FPS;
                double yaw = baseRot.yaw + (spinAxis == "yaw" ? spin * 360.0 * t / 3.0 : 0.0);
                double roll = baseRot.roll, pitch = baseRot.pitch;
                if (spinAxis == "roll") roll += spin * 360.0 * t / 3.0;
                else if (spinAxis == "pitch") pitch += spin * 360.0 * t / 3.0;
                if (swing != null)
                {
                    double sw = Py.F(swing, "deg", 30.0) * Math.Sin(2.0 * Math.PI * t / Math.Max(Py.F(swing, "period", 1.2), 0.05));
                    string ax = Py.S(swing, "axis", "yaw");
                    if (ax == "roll") roll += sw; else if (ax == "pitch") pitch += sw; else yaw += sw;
                }
                double s = baseScale * (1.0 + pulse * Math.Sin(t * 2.0 * Math.PI / 1.5));
                if (grow != null)
                {
                    double g0 = Py.F(grow, "from", 0.2), g1 = Py.F(grow, "to", 1.0);
                    double gk = Math.Max(0.0, Math.Min(1.0, (t - Py.F(grow, "delay", 0.0)) / Math.Max(Py.F(grow, "duration", 1.5), 1e-3)));
                    if (Py.S(grow, "ease") == "out") gk = 1.0 - Math.Pow(1.0 - gk, 2.6);
                    s *= g0 + (g1 - g0) * gk;
                }
                double lx = baseLoc.x, ly = baseLoc.y, lz = baseLoc.z;
                if (hasOrb)
                {
                    double a = oa0 + ow * t;
                    if (face) yaw += ow * t * 180.0 / Math.PI;
                    double rr = Math.Max(4.0, or - inward * t);
                    lx = ocx + rr * Math.Cos(a);
                    ly = ocy + rr * Math.Sin(a);
                    lz = baseLoc.z + bob * Math.Sin(2.0 * a);
                    if (vertical) { lx = baseLoc.x; ly = ocx + rr * Math.Cos(a); lz = ocy + rr * Math.Sin(a); }
                }
                if (drift != null)
                {
                    V3 dv = UeMath.UnityToUe(drift, 100.0);
                    double fac = driftDecay <= 0.0 ? t : (1.0 - Math.Exp(-driftDecay * t)) / driftDecay;
                    lx += dv.x * fac; ly += dv.y * fac; lz += dv.z * fac;
                }
                if (startLoc != null)
                {
                    V3 sl = startLoc.Value;
                    double k = Math.Max(0.0, Math.Min(1.0, (t - delay) / Math.Max(flight, 1e-3)));
                    lx = sl.x + (baseLoc.x - sl.x) * k;
                    ly = sl.y + (baseLoc.y - sl.y) * k;
                    lz = sl.z + (baseLoc.z - sl.z) * k + lift * 4.0 * k * (1.0 - k);
                }
                double km = s / Math.Max(baseScale, 1e-6);
                keys[ki] = new[] { lx, ly, lz, roll, pitch, yaw, baseScaleVec.x * km, baseScaleVec.y * km, baseScaleVec.z * km };
            }
            return keys;
        }
    }
}
