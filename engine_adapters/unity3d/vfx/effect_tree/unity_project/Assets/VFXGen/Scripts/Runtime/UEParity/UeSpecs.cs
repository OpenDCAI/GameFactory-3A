using System;
using System.Collections.Generic;

namespace VFXGen.UEParity
{
    public enum MatKind { Tree, Points, SixWay, AssetLit, Vat, Custom, Decal }

    /// <summary>A 256x1 LUT: a file, a synthesised gradient (write_gradient_lut) or the rainbow.</summary>
    public sealed class LutSpec
    {
        public string file;
        public int[] c0, cMid, c1;
        public bool rainbow;

        public string Key => file ?? (rainbow ? "rainbow" :
            string.Join(",", c0) + "|" + (cMid == null ? "-" : string.Join(",", cMid)) + "|" + string.Join(",", c1));

        /// <summary>Exact bytes of write_gradient_lut / write_rainbow_lut (RGB, 256 texels).</summary>
        public byte[] Bytes()
        {
            var b = new byte[256 * 3];
            for (int i = 0; i < 256; i++)
            {
                if (rainbow)
                {
                    HsvToRgb(i / 256.0, 0.85, 1.0, out var r, out var g, out var bb);
                    b[i * 3] = (byte)(int)(r * 255); b[i * 3 + 1] = (byte)(int)(g * 255); b[i * 3 + 2] = (byte)(int)(bb * 255);
                    continue;
                }
                double t = i / 255.0;
                int[] a, e; double tt;
                if (cMid != null)
                {
                    if (t < 0.5) { a = c0; e = cMid; tt = t * 2; }
                    else { a = cMid; e = c1; tt = (t - 0.5) * 2; }
                }
                else { a = c0; e = c1; tt = t; }
                for (int k = 0; k < 3; k++) b[i * 3 + k] = (byte)(int)Math.Truncate(a[k] + (e[k] - a[k]) * tt);
            }
            return b;
        }

        /// <summary>colorsys.hsv_to_rgb.</summary>
        static void HsvToRgb(double h, double s, double v, out double r, out double g, out double b)
        {
            if (s == 0.0) { r = g = b = v; return; }
            int i = (int)(h * 6.0);
            double f = h * 6.0 - i, p = v * (1.0 - s), q = v * (1.0 - s * f), t = v * (1.0 - s * (1.0 - f));
            switch (i % 6)
            {
                case 0: r = v; g = t; b = p; break;
                case 1: r = q; g = v; b = p; break;
                case 2: r = p; g = v; b = t; break;
                case 3: r = p; g = q; b = v; break;
                case 4: r = t; g = p; b = v; break;
                default: r = v; g = p; b = q; break;
            }
        }
    }

    /// <summary>One material instance: which master, its vector/scalar parameters and textures.</summary>
    public sealed class MatSpec
    {
        public string name;
        public MatKind kind;
        /// <summary>Tree: additive / alpha / lit / opaque. Points: additive / alpha.</summary>
        public string master;
        public readonly Dictionary<string, double[]> vec = new Dictionary<string, double[]>();
        public readonly Dictionary<string, double> scalar = new Dictionary<string, double>();
        public string structTex, noiseTex, texA, texB;
        public LutSpec lut;
        /// <summary>Generated prop ref (AssetLit) or VAT bundle ref (Vat).</summary>
        public string assetRef;
        /// <summary>Custom materials (UeCustomMaterial.cs): source of the generated shader, the element it belongs
        /// to, its named textures (absolute paths), and the default material to fall back on when the shader does
        /// not compile: one per actor for meshes (Custom), one for the cards (Points with a shaderSource).</summary>
        public string shaderSource, element;
        public readonly Dictionary<string, string> textures = new Dictionary<string, string>();
        public readonly Dictionary<ActorSpec, MatSpec> fallbacks = new Dictionary<ActorSpec, MatSpec>();
        public MatSpec fallback;
    }

    public sealed class MeshSpec
    {
        /// <summary>Exported UE mesh name (Sphere, Cylinder, gen_human_dummy, soul ...).</summary>
        public string exported;
        /// <summary>Procedurally built geometry.</summary>
        public MeshData data;
        public string vatRef;
        public string Describe => exported ?? data?.name ?? ("vat:" + vatRef);
    }

    public sealed class LightSpec
    {
        public double cd, radiusCm = 220.0;
        public int[] rgb;
        public double start, appearance, total, dissipation, peak;
    }

    /// <summary>A placed actor in UE space, the analogue of one spawnable in the level sequence.</summary>
    public sealed class ActorSpec
    {
        public string element, name;
        public MeshSpec mesh;
        public MatSpec mat;
        public LightSpec light;
        public V3 loc;
        public Rot rot;
        public V3 scale = new V3(1, 1, 1);
        public List<object> motion;
        /// <summary>Spawn window [t0, t1] in seconds, or null (always spawned).</summary>
        public double[] window;
        public int? sortPriority;
        public bool castShadow;
        /// <summary>Transform keys every keyStep frames (9 values: loc xyz, roll pitch yaw, scale xyz) or null.
        /// Motion blocks are keyed every 3 frames (31 rows), program cards every frame.</summary>
        public double[][] keys;
        public int keyStep = 3;
        /// <summary>Per-actor shader values (program cards: _CmIdx, _CmLife0, _CmLife1), or null.</summary>
        public Dictionary<string, double> props;
    }

    public sealed class CompiledTree
    {
        public string effectId;
        public V3 camLoc, camTarget;
        public Rot camRot;
        public readonly List<ActorSpec> actors = new List<ActorSpec>();
        public readonly List<Dictionary<string, object>> elements = new List<Dictionary<string, object>>();
        public readonly List<string> degraded = new List<string>();
        /// <summary>Things the UE compiler did that the Unity executor approximates (Niagara templates, ...).</summary>
        public readonly List<string> unityNotes = new List<string>();
        /// <summary>Elements that carry a custom material, and the shaders of those that did not compile.</summary>
        public readonly List<string> customMaterials = new List<string>();
        public readonly List<string> customErrors = new List<string>();
        /// <summary>Elements drawn as program cards (gen: assets) and how many cards each has.</summary>
        public readonly Dictionary<string, int> programCards = new Dictionary<string, int>();
    }
}
