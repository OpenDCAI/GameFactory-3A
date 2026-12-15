using System.Collections.Generic;
using System.IO;
using UnityEngine;
using UnityEngine.Rendering;

namespace VFXGen.UEParity
{
    /// <summary>
    /// Ground-fluid VAT bank (FLUID_BANK, refs "fluid:&lt;variant&gt;"): UE plays SM_FluidVat with one MIC per element over
    /// MI_Fluid_&lt;variant&gt;. Mesh = the UE asset itself (exported vat_SM_FluidVat.uem), field atlas and crack texture
    /// straight from data/tex3b/vat (UE imports them linear; the field without mips), parameters from the
    /// compiler (UeCompiler.FluidParams). Playback follows the tree clock, so — unlike the goo VATs — it is in phase with UE.
    /// </summary>
    public static class UeFluid
    {
        static readonly Dictionary<string, Texture2D> Tex = new Dictionary<string, Texture2D>();

        static Texture2D Load(string path, bool mips)
        {
            if (Tex.TryGetValue(path, out var t) && t != null) return t;   // NewScene unloads it between batch trees
            if (!File.Exists(path)) return null;
            t = new Texture2D(2, 2, TextureFormat.RGBA32, mips, true) { name = Path.GetFileName(Path.GetDirectoryName(path)) + "/" + Path.GetFileName(path) };
            if (!t.LoadImage(File.ReadAllBytes(path), false)) return null;
            UeUnityAssets.FlipRows(t);                    // stored top row first: UE UVs used verbatim
            t.wrapMode = TextureWrapMode.Repeat;
            t.filterMode = mips ? FilterMode.Trilinear : FilterMode.Bilinear;
            t.Apply(mips, false);
            Tex[path] = t;
            return t;
        }

        public static void Build(UeAssets assets, ActorSpec a, GameObject host, List<string> warnings)
        {
            var spec = a.mat;
            var mesh = UeUnityAssets.Exported(assets, "vat_SM_FluidVat");
            var field = spec?.texA != null ? Load(spec.texA, false) : null;
            var cracks = spec?.texB != null ? Load(spec.texB, true) : null;
            if (mesh == null || field == null || cracks == null || !spec.vec.ContainsKey("ST0"))
            {
                warnings.Add(a.element + ": fluid VAT " + a.mesh.vatRef + " data missing (mesh / field / cracks / compiler params)");
                return;
            }
            mesh.bounds = new Bounds(mesh.bounds.center, mesh.bounds.size + new Vector3(0.2f, 1.6f, 0.2f));   // UE positive_bounds_extension z 80 cm
            var mat = new Material(Shader.Find("VFXGen/UEParity/Fluid")) { name = spec.name };
            mat.SetTexture("Field", field);
            mat.SetTexture("Cracks", cracks);
            foreach (var kv in spec.vec)
                mat.SetVector("_" + kv.Key, new Vector4((float)kv.Value[0], (float)kv.Value[1], (float)kv.Value[2], 0f));
            mat.SetFloat("_SkySpec", (float)Py.F(UeStage.Calib, "vat_sky_spec", 1.0));
            host.AddComponent<MeshFilter>().sharedMesh = mesh;
            var r = host.AddComponent<MeshRenderer>();
            r.sharedMaterial = mat;
            r.shadowCastingMode = ShadowCastingMode.On;   // masked DefaultLit: casts and receives like any opaque UE mesh
            r.receiveShadows = true;
        }
    }
}
