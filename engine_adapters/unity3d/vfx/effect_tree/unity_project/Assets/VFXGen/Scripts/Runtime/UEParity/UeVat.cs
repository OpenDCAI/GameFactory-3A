using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using UnityEngine;
using UnityEngine.Rendering;
using VFXGen.Modules;

namespace VFXGen.UEParity
{
    /// <summary>
    /// VAT bundles (branch 6 of place_element): the three goo packs UE plays with its own baked assets
    /// (SM_GooVat / SM_GooMetaball / SM_GooOfficial). Data come from prep_vat.py (same bake as UE);
    /// material constants from the UE masters (ue_vat_materials.json). Playback runs on the tree clock;
    /// UE's materials read the engine's real-time Time, so the loop phase is not reproducible exactly.
    /// </summary>
    public static class UeVat
    {
        sealed class Pack { public Mesh mesh; public Texture2D tex; public Dictionary<string, object> meta; }
        static readonly Dictionary<string, Pack> Cache = new Dictionary<string, Pack>();

        // UE master constants per bundle (ue_vat_materials.json, probe_ue_vat.py)
        static readonly Dictionary<string, (bool lit, float lutGain, float opacity)> MASTER = new Dictionary<string, (bool, float, float)> {
            ["goo_vat_local"] = (false, 6.0f, 0.82f), ["goo_vat_metaball"] = (true, 1.6f, 1f), ["official_gooball_vat"] = (true, 1.6f, 1f) };

        static Pack Load(string dir, string reference)
        {
            // NewScene between batch trees unloads unreferenced meshes/textures: re-read when destroyed
            if (Cache.TryGetValue(reference, out var p) && p.mesh != null && p.tex != null) return p;
            string bin = Path.Combine(dir, reference + ".vat"), js = Path.Combine(dir, reference + ".json");
            if (!File.Exists(bin) || !File.Exists(js)) return null;
            p = new Pack { meta = TreeJson.ParseObject(File.ReadAllText(js, Encoding.UTF8)) };
            using (var br = new BinaryReader(File.OpenRead(bin)))
            {
                if (new string(br.ReadChars(4)) != "VAT1") throw new InvalidDataException(bin);
                int nv = br.ReadInt32(), nt = br.ReadInt32(), w = br.ReadInt32(), h = br.ReadInt32();
                var v = new Vector3[nv];
                var idx = new Vector2[nv];
                for (int i = 0; i < nv; i++)
                {
                    float x = br.ReadSingle(), y = br.ReadSingle(), z = br.ReadSingle();
                    v[i] = UeUnityAssets.Pos(new V3(x, y, z));
                    idx[i] = new Vector2(i, 0);
                }
                var tris = new int[nt * 3];
                for (int i = 0; i < nt; i++)
                {
                    int a = br.ReadInt32(), b = br.ReadInt32(), c = br.ReadInt32();
                    tris[i * 3] = a; tris[i * 3 + 1] = c; tris[i * 3 + 2] = b;   // UE → Unity winding
                }
                var m = new Mesh { name = "vat_" + reference, indexFormat = nv > 65000 ? IndexFormat.UInt32 : IndexFormat.UInt16 };
                m.vertices = v;
                m.uv2 = idx;
                m.triangles = tris;
                m.RecalculateNormals();
                m.bounds = new Bounds(Vector3.zero, Vector3.one * 20f);
                p.mesh = m;
                var px = new Color[w * h];
                for (int i = 0; i < w * h; i++) px[i] = new Color(br.ReadSingle(), br.ReadSingle(), br.ReadSingle(), 1f);
                var t = new Texture2D(w, h, TextureFormat.RGBAFloat, false, true) { name = "vat_" + reference, filterMode = FilterMode.Point, wrapMode = TextureWrapMode.Clamp };
                t.SetPixels(px);   // rows top-first, matching UE's v (see UeUnityAssets.FlipRows)
                t.Apply(false, false);
                p.tex = t;
            }
            Cache[reference] = p;
            return p;
        }

        public static IUeTickable Build(UeAssets assets, ActorSpec a, GameObject host, List<string> warnings)
        {
            string reference = a.mesh.vatRef;
            if (reference != null && reference.StartsWith("fluid:")) { UeFluid.Build(assets, a, host, warnings); return null; }
            if (!MASTER.TryGetValue(reference, out var mc))
            {
                warnings.Add(a.element + ": VAT bundle " + reference + " has no Unity player (the self-baked lava_flow_vat is not ported)");
                return null;
            }
            var pack = Load(Path.Combine(assets.exportRoot, "vat"), reference);
            if (pack == null) { warnings.Add(a.element + ": VAT data missing for " + reference + " (run prep_vat.py)"); return null; }
            var meta = pack.meta;
            var mat = new Material(Shader.Find("VFXGen/UEParity/Vat")) { name = "vat_" + reference };
            mat.SetTexture("_VatTex", pack.tex);
            mat.SetTexture("_LUTTex", UeUnityAssets.Texture(Path.Combine(assets.exportRoot, "vat_lut_M_VFX_GooVat.tga")));
            double nv = Py.F(meta, "num_vertices", 1);
            mat.SetVector("_P0", new Vector4(0.5f, (float)Py.F(meta, "num_frames", 1), 1f, 0f));
            var mn = Py.Vec(Py.Get(meta, "offset_min")); var sp = Py.Vec(Py.Get(meta, "offset_span"));
            mat.SetVector("_Meta0", new Vector4((float)mn[0], (float)mn[1], (float)mn[2], 0));
            mat.SetVector("_Meta1", new Vector4((float)sp[0], (float)sp[1], (float)sp[2], 0));
            mat.SetVector("_Meta2", new Vector4((float)Py.F(meta, "radius", 60), mc.lutGain, 0, 0));
            mat.SetVector("_Meta3", new Vector4((float)nv, (float)Py.F(meta, "cols_per_row", nv), (float)Py.F(meta, "rows_per_frame", 1), 0));
            mat.SetFloat("_Intensity", 1.5f);
            mat.SetFloat("_Opacity", mc.opacity);
            mat.SetFloat("_Lit", mc.lit ? 1f : 0f);
            mat.SetFloat("_BlurScale", reference == "official_gooball_vat" ? 0f : 1f);
            mat.SetVector("_VatCalib", new Vector4((float)Py.F(UeStage.Calib, "vat_sky_spec", 1.0), (float)Py.F(UeStage.Calib, "vat_transmission", 1.0), 0, 0));
            if (mc.lit)
            {   // UE: Masked subsurface (opaque coverage)
                mat.SetFloat("_SrcBlend", (float)BlendMode.One); mat.SetFloat("_DstBlend", (float)BlendMode.Zero);
                mat.SetFloat("_ZWrite", 1f); mat.renderQueue = 2450;
            }
            else
            {
                mat.SetFloat("_SrcBlend", (float)BlendMode.SrcAlpha); mat.SetFloat("_DstBlend", (float)BlendMode.OneMinusSrcAlpha);
                mat.SetFloat("_ZWrite", 0f); mat.renderQueue = 3000;
            }
            host.AddComponent<MeshFilter>().sharedMesh = pack.mesh;
            var r = host.AddComponent<MeshRenderer>();
            r.sharedMaterial = mat;
            r.shadowCastingMode = mc.lit ? ShadowCastingMode.On : ShadowCastingMode.Off;
            r.receiveShadows = true;
            if (reference == "official_gooball_vat")
                warnings.Add(a.element + ": official GooBall soup: UE motion blur on its incoherent per-vertex velocities (clamped screen-space smear) not reproduced");
            if (Py.S(meta, "tex") == "png" && reference == "official_gooball_vat")
                warnings.Add(a.element + ": official GooBall VAT played from the 8-bit PNG (UE uses the float EXR)");
            return null;
        }
    }
}
