using System;
using System.Collections.Generic;
using System.IO;
using System.Numerics;
using System.Security.Cryptography;
using System.Text;
using VFXGen.Modules;

namespace VFXGen.UEParity
{
    /// <summary>
    /// File-side knowledge the UE compiler reads at compile time: the texture bank (bank:&lt;cls&gt;),
    /// the flipbook atlas bank (flip:&lt;cls&gt;), texture edge statistics, the relation bind list and
    /// the generated-prop index. Paths resolve exactly as tree_compile_b.resolve_texture_ref / make_mic.
    /// </summary>
    public sealed class UeAssets
    {
        /// <summary>Data root: the folder that holds data/ (executor_ue in the release package).</summary>
        public readonly string repoRoot;
        /// <summary>Directory written by export_ue_assets.py (meshes/, stage.json).</summary>
        public readonly string exportRoot;

        /// <summary>Asset path written in a tree: absolute paths as they are, relative ones (data/assets/...) under the data root.</summary>
        public string RepoPath(string p) => string.IsNullOrEmpty(p) || Path.IsPathRooted(p) ? p : Path.Combine(repoRoot, p);
        public string LutDir => Path.Combine(repoRoot, "data", "tex3b", "luts");
        public string NoiseDir => Path.Combine(repoRoot, "data", "tex3b", "shape_noise");
        string BankRoot => Path.Combine(repoRoot, "data", "tex3b");

        Dictionary<string, List<Dictionary<string, object>>> bank, flip;
        Dictionary<string, object> texEdge, bindAll, genIndex, meshIndex;

        /// <summary>Resolution log (seed key → record), the BANK_PICKS of the report.</summary>
        public readonly Dictionary<string, Dictionary<string, object>> picks = new Dictionary<string, Dictionary<string, object>>();

        public UeAssets(string repoRoot, string exportRoot)
        {
            this.repoRoot = repoRoot;
            this.exportRoot = exportRoot;
        }

        static Dictionary<string, object> LoadJson(string path) =>
            File.Exists(path) ? TreeJson.ParseObject(File.ReadAllText(path, Encoding.UTF8)) : new Dictionary<string, object>();

        static int IdNum(Dictionary<string, object> e)
        {
            string id = Py.S(e, "id", "x_0");
            int k = id.LastIndexOf('_');
            return int.TryParse(id.Substring(k + 1), out var n) ? n : 0;
        }

        static Dictionary<string, List<Dictionary<string, object>>> ByClass(Dictionary<string, object> man)
        {
            var by = new Dictionary<string, List<Dictionary<string, object>>>();
            foreach (var o in Py.L(Py.Get(man, "entries")))
            {
                var e = Py.D(o);
                string cls = Py.S(e, "cls");
                if (cls == null) continue;
                if (!by.TryGetValue(cls, out var l)) by[cls] = l = new List<Dictionary<string, object>>();
                l.Add(e);
            }
            foreach (var l in by.Values) StableSort(l, (a, b) => IdNum(a).CompareTo(IdNum(b)));
            return by;
        }

        static void StableSort<T>(List<T> l, Comparison<T> cmp)
        {
            var idx = new List<(T v, int i)>();
            for (int i = 0; i < l.Count; i++) idx.Add((l[i], i));
            idx.Sort((a, b) => { int c = cmp(a.v, b.v); return c != 0 ? c : a.i.CompareTo(b.i); });
            for (int i = 0; i < l.Count; i++) l[i] = idx[i].v;
        }

        Dictionary<string, List<Dictionary<string, object>>> Bank =>
            bank ?? (bank = ByClass(LoadJson(Path.Combine(repoRoot, "data", "kb", "texture_bank.json"))));

        Dictionary<string, List<Dictionary<string, object>>> Flip =>
            flip ?? (flip = ByClass(LoadJson(Path.Combine(repoRoot, "data", "kb", "flipbook_atlas_bank.json"))));

        public static string Md5Hex(string s)
        {
            using (var md5 = MD5.Create())
            {
                var h = md5.ComputeHash(Encoding.UTF8.GetBytes(s));
                var sb = new StringBuilder();
                foreach (var b in h) sb.Append(b.ToString("x2"));
                return sb.ToString();
            }
        }

        /// <summary>int(md5(s).hexdigest(), 16) % n.</summary>
        public static int HashPick(string s, int n) =>
            (int)(BigInteger.Parse("0" + Md5Hex(s), System.Globalization.NumberStyles.HexNumber) % n);

        static void ParseRef(string body, out string cls, out Dictionary<string, string> attrs, out string idx)
        {
            int hash = body.IndexOf('#');
            cls = hash >= 0 ? body.Substring(0, hash) : body;
            idx = hash >= 0 ? body.Substring(hash + 1) : "";
            cls = cls.Trim();
            attrs = new Dictionary<string, string>();
            if (cls.Contains("{") && cls.EndsWith("}"))
            {
                int b = cls.IndexOf('{');
                string a = cls.Substring(b + 1, cls.Length - b - 2);
                cls = cls.Substring(0, b).Trim();
                foreach (var kv in a.Split(','))
                {
                    int c = kv.IndexOf(':');
                    if (c < 0) continue;
                    string k = kv.Substring(0, c).Trim(), v = kv.Substring(c + 1).Trim();
                    if (k.Length > 0 && v.Length > 0) attrs[k] = v;
                }
            }
        }

        static bool IsDigits(string s)
        {
            s = s.Trim();
            if (s.Length == 0) return false;
            foreach (char ch in s) if (ch < '0' || ch > '9') return false;
            return true;
        }

        static bool AttrsMatch(Dictionary<string, object> e, Dictionary<string, string> attrs)
        {
            var ea = Py.D(Py.Get(e, "attrs"));
            foreach (var kv in attrs)
                if (Py.S(ea, kv.Key) != kv.Value) return false;
            return true;
        }

        Dictionary<string, object> FlipPick(string reference, string seedKey)
        {
            ParseRef(reference.Substring(5), out var cls, out var attrs, out var idx);
            if (!Flip.TryGetValue(cls, out var rows) || rows.Count == 0) return null;
            var pool = rows.FindAll(r => !Py.Truthy(Py.Get(r, "pin_only")));
            if (pool.Count == 0) pool = rows;
            if (attrs.Count > 0 && !IsDigits(idx))
            {
                var f = pool.FindAll(r => AttrsMatch(r, attrs));
                if (f.Count > 0) pool = f;
            }
            if (IsDigits(idx)) return rows[int.Parse(idx.Trim()) % rows.Count];
            return pool[HashPick(seedKey + "|" + cls, pool.Count)];
        }

        /// <summary>flip_grid: cols / rows / oneshot / fps_default, or null.</summary>
        public Dictionary<string, object> FlipGrid(string reference)
        {
            var e = FlipPick(reference, "_");
            if (e == null) return null;
            return new Dictionary<string, object> {
                ["cols"] = Py.F(e, "cols", 1), ["rows"] = Py.F(e, "rows", 1),
                ["oneshot"] = Py.Truthy(Py.Get(e, "oneshot")), ["fps_default"] = Py.F(e, "fps_default", 12) };
        }

        /// <summary>resolve_texture_ref: bank:/flip: → repo-relative or absolute path; else unchanged.</summary>
        public string ResolveTextureRef(string reference, string seedKey, List<string> degradeLog)
        {
            if (reference == null) return null;
            if (reference.StartsWith("flip:"))
            {
                var e = FlipPick(reference, seedKey);
                if (e == null)
                {
                    degradeLog?.Add($"flipbook 库没有 {reference},退回 smoke_shape.png");
                    return "smoke_shape.png";
                }
                string p = Path.Combine(BankRoot, Py.S(e, "file"));
                picks[seedKey] = new Dictionary<string, object> { ["ref"] = reference, ["resolved"] = p, ["kind"] = "flipbook" };
                return p;
            }
            if (!reference.StartsWith("bank:")) return reference;
            ParseRef(reference.Substring(5), out var cls, out var attrs, out var idx);
            if (!Bank.TryGetValue(cls, out var rows2) || rows2.Count == 0)
            {
                string fb = BankFallback(cls);
                picks[seedKey] = new Dictionary<string, object> { ["ref"] = reference, ["resolved"] = fb, ["why"] = "class empty" };
                degradeLog?.Add($"纹理库里没有类 {cls},退回 {fb}");
                return fb;
            }
            var bse = rows2.FindAll(r => !Py.Truthy(Py.Get(r, "pin_only")));
            if (bse.Count == 0) bse = rows2;
            var pool2 = bse;
            if (attrs.Count > 0 && !IsDigits(idx))
            {
                pool2 = bse.FindAll(r => AttrsMatch(r, attrs));
                if (pool2.Count == 0) pool2 = bse;
            }
            Dictionary<string, object> ent = IsDigits(idx)
                ? rows2[int.Parse(idx.Trim()) % rows2.Count]
                : pool2[HashPick(seedKey + "|" + cls, pool2.Count)];
            string rel = ("data/tex3b/" + Py.S(ent, "file")).Replace('\\', '/');
            picks[seedKey] = new Dictionary<string, object> { ["ref"] = reference, ["resolved"] = rel, ["id"] = Py.S(ent, "id") };
            return rel;
        }

        static string BankFallback(string cls)
        {
            switch (cls)
            {
                case "ring_thin": return "patterns/ring_thin.png";
                case "magic_circle": return "patterns/magic_circle.png";
                case "rune_glyph": return "patterns/hex_sigil.png";
                case "swirl": return "patterns/spiral.png";
                case "radial_burst": return "patterns/spokes.png";
                case "smoke_wisp": return "smoke_shape.png";
                case "noise_tile": return "patterns/aura.png";
                case "streak_bar": return "patterns/bar.png";
                case "glow_point": return "patterns/aura.png";
                case "flare_star": return "patterns/aura.png";
                case "spark_splash": return "patterns/dust_blob.png";
                case "slash_arc": return "patterns/ring_half.png";
                case "pattern_deco": return "patterns/grid.png";
                case "object_shape": return "patterns/leaf.png";
                default: return "smoke_shape.png";
            }
        }

        /// <summary>make_mic's StructTex lookup: absolute / repo-relative / shape_noise-relative.</summary>
        public string StructPath(string resolved)
        {
            if (Path.IsPathRooted(resolved)) return resolved;
            string repoRel = Path.Combine(repoRoot, resolved.Replace('/', Path.DirectorySeparatorChar));
            if (File.Exists(repoRel)) return repoRel;
            return Path.Combine(NoiseDir, resolved.Replace('/', Path.DirectorySeparatorChar));
        }

        public string LutPath(string lut) =>
            Path.IsPathRooted(lut) ? lut : Path.Combine(LutDir, lut.Replace('/', Path.DirectorySeparatorChar));

        public string Rel(string abs)
        {
            string a = abs.Replace('\\', '/'), r = repoRoot.Replace('\\', '/').TrimEnd('/') + "/";
            return a.StartsWith(r, StringComparison.OrdinalIgnoreCase) ? a.Substring(r.Length) : a;
        }

        /// <summary>_tex_edge: mean grey of the texture's outer ring (texture_edge.json), 0 when unknown.</summary>
        public double TexEdge(string rel)
        {
            if (texEdge == null)
                texEdge = Py.D(Py.Get(LoadJson(Path.Combine(repoRoot, "data", "kb", "texture_edge.json")), "edge_mean"));
            return Py.F(texEdge, (rel ?? "").Replace('\\', '/'), 0.0);
        }

        Dictionary<string, object> texContent;
        /// <summary>_tex_content: card content scale (data/kb/texture_content_scale.json), 1 when unknown.</summary>
        public double TexContentScale(string rel)
        {
            if (texContent == null)
            {
                string p = Path.Combine(repoRoot, "data", "kb", "texture_content_scale.json");
                texContent = File.Exists(p) ? Py.D(Py.Get(LoadJson(p), "scale")) : new Dictionary<string, object>();
            }
            return Py.F(texContent, (rel ?? "").Replace('\\', '/'), 1.0);
        }

        Dictionary<string, object> fluidStyles;
        public Dictionary<string, object> FluidStyles =>
            fluidStyles ?? (fluidStyles = LoadJson(Path.Combine(repoRoot, "data", "kb", "fluid_styles.json")));
        public string FluidBankDir => Path.Combine(repoRoot, "data", "tex3b", "vat", "fluid_bank");
        public Dictionary<string, object> FluidMeta(string vid)
        {
            string p = Path.Combine(FluidBankDir, vid, "meta.json");
            return File.Exists(p) ? LoadJson(p) : null;
        }

        /// <summary>relations_bind.json entries for one effect: (type, source, target) triples.</summary>
        public HashSet<string> BindList(string effectId)
        {
            if (bindAll == null)
                bindAll = Py.D(Py.Get(LoadJson(Path.Combine(repoRoot, "data", "kb", "relations_bind.json")), "bind"));
            var r = new HashSet<string>();
            foreach (var o in Py.L(Py.Get(bindAll, effectId ?? "")))
            {
                var x = Py.D(o);
                r.Add(Py.S(x, "type") + "|" + Py.S(x, "source") + "|" + Py.S(x, "target"));
            }
            return r;
        }

        Dictionary<string, List<Dictionary<string, object>>> meshBank;

        /// <summary>resolve_mesh_ref: mesh:&lt;cls&gt;{attrs}[#idx] → repo-relative mesh file, or null.</summary>
        public string ResolveMeshRef(string reference, string seedKey, Action<string> degrade)
        {
            if (meshBank == null) meshBank = ByClass(LoadJson(Path.Combine(repoRoot, "data", "kb", "mesh_bank.json")));
            ParseRef(reference.Substring(5), out var cls, out var attrs, out var idx);
            if (!meshBank.TryGetValue(cls, out var rows) || rows.Count == 0) { degrade?.Invoke($"网格库里没有类 {cls}"); return null; }
            Dictionary<string, object> e;
            if (IsDigits(idx)) e = rows[int.Parse(idx.Trim()) % rows.Count];
            else
            {
                var pool = rows.FindAll(r => !Py.Truthy(Py.Get(r, "pin_only")) && Py.S(r, "license") != "tutorial");
                if (attrs.Count > 0) { var f = pool.FindAll(r => AttrsMatch(r, attrs)); if (f.Count > 0) pool = f; }
                if (pool.Count == 0) { degrade?.Invoke($"网格类 {cls} 没有可哈希取的条目(全是 pin_only),请用 #idx 钉张"); return null; }
                e = pool[HashPick(seedKey + "|" + cls, pool.Count)];
            }
            string file = Py.S(e, "file");
            return file.StartsWith("data/") ? file : ("data/tex3b/" + file).Replace("\\", "/");
        }

        /// <summary>gen_mesh/index.json entry for a prop ref, or null.</summary>
        public Dictionary<string, object> GenMesh(string reference)
        {
            if (genIndex == null) genIndex = LoadJson(Path.Combine(repoRoot, "data", "assets", "gen_mesh", "index.json"));
            var e = Py.Get(genIndex, reference ?? "") as Dictionary<string, object>;
            return e != null && Py.S(e, "status") == "done" ? e : null;
        }

        /// <summary>Exported UE mesh (export_ue_assets.py) by name: path + bounds.</summary>
        public Dictionary<string, object> ExportedMesh(string name)
        {
            if (meshIndex == null) meshIndex = LoadJson(Path.Combine(exportRoot, "meshes", "index.json"));
            return Py.Get(meshIndex, name) as Dictionary<string, object>;
        }

        public string ExportedMeshFile(string name) => Path.Combine(exportRoot, "meshes", name + ".uem");
    }
}
