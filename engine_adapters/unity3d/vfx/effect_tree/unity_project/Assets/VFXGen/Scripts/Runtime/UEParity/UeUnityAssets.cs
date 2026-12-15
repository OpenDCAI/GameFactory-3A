using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using UnityEngine;
using VFXGen.Modules;

namespace VFXGen.UEParity
{
    /// <summary>
    /// Unity-side resource loading for the UE-parity runtime: textures as UE imports them (sRGB, wrap,
    /// mipmapped; six-way maps linear), synthesised LUTs, meshes converted from UE local space, and
    /// the base-colour / metallic-roughness maps of generated GLB props. Everything is cached per path.
    /// </summary>
    public static class UeUnityAssets
    {
        static readonly Dictionary<string, Texture2D> Tex = new Dictionary<string, Texture2D>();
        /// <summary>Sample 8-bit greyscale PNGs without sRGB decode (calibration switch, stage_calib "gray_linear").</summary>
        public static bool GrayLinear;

        static bool IsGrayPng(byte[] b) => b.Length > 26 && b[0] == 0x89 && b[1] == (byte)'P' && (b[25] == 0 || b[25] == 4);
        static readonly Dictionary<string, Mesh> Meshes = new Dictionary<string, Mesh>();

        public static void ClearCache()
        {
            Tex.Clear();
            Meshes.Clear();
        }

        // ------------------------------------------------------------------ coordinates
        /// <summary>UE world/local cm → Unity metres: Unity (x, y, z) = (Y, Z, X) / 100 (a proper rotation).</summary>
        public static Vector3 Pos(V3 p) => new Vector3((float)(p.y * 0.01), (float)(p.z * 0.01), (float)(p.x * 0.01));
        public static Vector3 Dir(V3 d) => new Vector3((float)d.y, (float)d.z, (float)d.x);

        /// <summary>FRotator → Unity rotation of the same object (local UE axes mapped the same way).</summary>
        public static Quaternion Rotation(Rot r)
        {
            UeMath.Axes(r, out var X, out _, out var Z);
            return Quaternion.LookRotation(Dir(X), Dir(Z));
        }

        /// <summary>UE scale3d (X, Y, Z) → Unity localScale on (Y, Z, X).</summary>
        public static Vector3 Scale(V3 s) => new Vector3((float)s.y, (float)s.z, (float)s.x);

        // ------------------------------------------------------------------ textures
        public static Texture2D Texture(string path, bool linear = false)
        {
            if (string.IsNullOrEmpty(path)) return null;
            string key = (linear ? "L|" : "S|") + path;
            if (Tex.TryGetValue(key, out var t) && t != null) return t;
            if (!File.Exists(path)) { Debug.LogWarning("[UEParity] texture missing: " + path); return null; }
            byte[] bytes = File.ReadAllBytes(path);
            if (path.EndsWith(".tga", StringComparison.OrdinalIgnoreCase)) t = LoadTga(bytes, linear);
            else
            {
                if (GrayLinear && IsGrayPng(bytes)) linear = true;
                t = new Texture2D(2, 2, TextureFormat.RGBA32, true, linear);
                if (!t.LoadImage(bytes, false)) { Debug.LogWarning("[UEParity] cannot decode " + path); return null; }
                FlipRows(t);
            }
            t.name = Path.GetFileName(path);
            t.wrapMode = TextureWrapMode.Repeat;
            t.filterMode = FilterMode.Trilinear;
            t.anisoLevel = 4;
            t.Apply(true, false);
            Tex[key] = t;
            return t;
        }

        /// <summary>
        /// Store images top row first. UE samples UV (0,0) at the image's top-left, Unity at the bottom-left;
        /// flipping the storage once keeps every mesh UV and every UV-based expression of the UE material
        /// (polar rings, height masks, stream heads, disc crops) numerically identical.
        /// </summary>
        public static void FlipRows(Texture2D t)
        {
            int w = t.width, h = t.height;
            var px = t.GetPixels32();
            var o = new Color32[px.Length];
            for (int y = 0; y < h; y++) Array.Copy(px, y * w, o, (h - 1 - y) * w, w);
            t.SetPixels32(o);
        }

        /// <summary>Uncompressed or RLE truecolour TGA (24/32 bit), as shipped with the six-way samples.</summary>
        static Texture2D LoadTga(byte[] b, bool linear)
        {
            int idLen = b[0], type = b[2];
            int w = b[12] | (b[13] << 8), h = b[14] | (b[15] << 8), bpp = b[16], desc = b[17];
            int bytesPer = bpp / 8, p = 18 + idLen;
            var px = new Color32[w * h];
            int n = 0;
            Color32 Read(ref int q)
            {
                byte bb = b[q], gg = b[q + 1], rr = b[q + 2], aa = bytesPer == 4 ? b[q + 3] : (byte)255;
                q += bytesPer;
                return new Color32(rr, gg, bb, aa);
            }
            if (type == 2)
                while (n < w * h) px[n++] = Read(ref p);
            else if (type == 10)
                while (n < w * h)
                {
                    int hdr = b[p++], cnt = (hdr & 0x7f) + 1;
                    if ((hdr & 0x80) != 0) { var c = Read(ref p); for (int k = 0; k < cnt && n < w * h; k++) px[n++] = c; }
                    else for (int k = 0; k < cnt && n < w * h; k++) px[n++] = Read(ref p);
                }
            else throw new NotSupportedException("TGA type " + type);
            bool topOrigin = (desc & 0x20) != 0;
            if (!topOrigin)   // want the image's top row first (see FlipRows)
            {
                var flip = new Color32[w * h];
                for (int y = 0; y < h; y++) Array.Copy(px, (h - 1 - y) * w, flip, y * w, w);
                px = flip;
            }
            var t = new Texture2D(w, h, TextureFormat.RGBA32, true, linear);
            t.SetPixels32(px);
            return t;
        }

        public static Texture2D Lut(UeAssets assets, LutSpec spec)
        {
            if (spec == null) return Texture(assets.LutPath("lut_fire.png"));
            if (spec.file != null) return Texture(assets.LutPath(spec.file));
            string key = "LUT|" + spec.Key;
            if (Tex.TryGetValue(key, out var t) && t != null) return t;
            t = new Texture2D(256, 1, TextureFormat.RGB24, true, false) { name = "lut_" + spec.Key };
            t.SetPixelData(spec.Bytes(), 0);
            t.wrapMode = TextureWrapMode.Repeat;
            t.filterMode = FilterMode.Trilinear;
            t.Apply(true, false);
            Tex[key] = t;
            return t;
        }

        // ------------------------------------------------------------------ meshes
        public static Mesh Mesh(MeshData d)
        {
            var m = new Mesh { name = d.name, indexFormat = d.pos.Count > 65000 ? UnityEngine.Rendering.IndexFormat.UInt32 : UnityEngine.Rendering.IndexFormat.UInt16 };
            var v = new Vector3[d.pos.Count];
            var uv = new Vector2[d.pos.Count];
            for (int i = 0; i < v.Length; i++)
            {
                v[i] = Pos(d.pos[i]);
                uv[i] = new Vector2((float)d.u[i], (float)d.v[i]);   // UE UVs verbatim; textures are stored flipped
            }
            m.vertices = v;
            m.uv = uv;
            // UE's front faces wind the other way once mapped into Unity's basis: reverse every triangle
            var tris = new List<int>(d.tris.Count);
            for (int i = 0; i + 2 < d.tris.Count; i += 3) { tris.Add(d.tris[i]); tris.Add(d.tris[i + 2]); tris.Add(d.tris[i + 1]); }
            if (d.sections != null && d.sections.Count > 1)
            {
                m.subMeshCount = d.sections.Count;
                for (int s = 0; s < d.sections.Count; s++)
                    m.SetTriangles(tris.GetRange(d.sections[s][0], d.sections[s][1]), s);
            }
            else m.SetTriangles(tris, 0);
            if (d.nrm != null && d.nrm.Count == d.pos.Count)
            {
                var n = new Vector3[d.nrm.Count];
                for (int i = 0; i < n.Length; i++) n[i] = Dir(d.nrm[i]).normalized;
                m.normals = n;
            }
            // procedural meshes: UE builds them with build_from_static_mesh_descriptions, which leaves every
            // normal at zero (noted when the UE fluid masters were built; exported OBJ of the SM_Goo* meshes) — keep that
            else m.normals = new Vector3[d.pos.Count];
            // UE sorts translucency by the bounds origin, which for a point cloud is the centre of its points
            // (bounds_scale only widens the box). Keep that centre so the cloud sorts as in UE, with a wide box
            // so the quads the shader expands and moves are never culled.
            m.RecalculateBounds();
            if (d.pointCloud) m.bounds = new Bounds(m.bounds.center, Vector3.one * 200f);
            return m;
        }

        public static Mesh Exported(UeAssets assets, string name)
        {
            if (Meshes.TryGetValue(name, out var m) && m != null) return m;
            string f = assets.ExportedMeshFile(name);
            if (!File.Exists(f)) { Debug.LogWarning("[UEParity] exported mesh missing: " + f); return null; }
            m = Mesh(UeGeometry.LoadUem(f));
            Meshes[name] = m;
            return m;
        }

        // ------------------------------------------------------------------ GLB prop materials
        /// <summary>Base colour (sRGB), and URP metallic/smoothness (R metal, A smooth) from a GLB's first material.</summary>
        public static void GlbMaterial(string glbPath, out Texture2D baseColor, out Texture2D metalSmooth,
            out float metallic, out float smoothness, out Color factor)
        {
            baseColor = metalSmooth = null;
            metallic = 1f; smoothness = 0f; factor = Color.white;
            string kb = "GLBB|" + glbPath, km = "GLBM|" + glbPath;
            byte[] b = File.ReadAllBytes(glbPath);
            int jsonLen = BitConverter.ToInt32(b, 12);
            var json = TreeJson.ParseObject(Encoding.UTF8.GetString(b, 20, jsonLen));
            int binStart = 20 + jsonLen + 8;
            var mats = Py.L(Py.Get(json, "materials"));
            if (mats.Count == 0) return;
            var pbr = Py.D(Py.Get(Py.D(mats[0]), "pbrMetallicRoughness"));
            metallic = (float)Py.F(pbr, "metallicFactor", 1.0);
            float rough = (float)Py.F(pbr, "roughnessFactor", 1.0);
            smoothness = 1f - rough;
            var bcf = Py.L(Py.Get(pbr, "baseColorFactor"));
            if (bcf.Count == 4) factor = new Color((float)Py.F(bcf[0]), (float)Py.F(bcf[1]), (float)Py.F(bcf[2]), (float)Py.F(bcf[3]));
            Texture2D Img(string slot, bool linear)
            {
                var ti = Py.Get(Py.D(Py.Get(pbr, slot)), "index");
                if (ti == null) return null;
                var tex = Py.D(Py.L(Py.Get(json, "textures"))[Py.I(ti)]);
                var img = Py.D(Py.L(Py.Get(json, "images"))[Py.I(Py.Get(tex, "source"))]);
                var bv = Py.D(Py.L(Py.Get(json, "bufferViews"))[Py.I(Py.Get(img, "bufferView"))]);
                int off = Py.I(bv, "byteOffset", 0), len = Py.I(bv, "byteLength", 0);
                var bytes = new byte[len];
                Array.Copy(b, binStart + off, bytes, 0, len);
                var t = new Texture2D(2, 2, TextureFormat.RGBA32, true, linear);
                t.LoadImage(bytes, false);
                FlipRows(t);
                t.wrapMode = TextureWrapMode.Repeat;
                t.filterMode = FilterMode.Trilinear;
                return t;
            }
            // a cached texture destroyed by NewScene (batch renders) compares == null: rebuild it
            if (!Tex.TryGetValue(kb, out baseColor) || baseColor == null) { baseColor = Img("baseColorTexture", false); Tex[kb] = baseColor; }
            if (!Tex.TryGetValue(km, out metalSmooth) || metalSmooth == null)
            {
                var mr = Img("metallicRoughnessTexture", true);
                if (mr != null)
                {
                    var px = mr.GetPixels32();
                    for (int i = 0; i < px.Length; i++)   // glTF: G roughness, B metallic → URP: R metallic, A smoothness
                        px[i] = new Color32(px[i].b, 0, 0, (byte)(255 - px[i].g));
                    mr.SetPixels32(px);
                    mr.Apply(true, false);
                }
                metalSmooth = mr;
                Tex[km] = metalSmooth;
            }
        }
    }
}
