using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;

namespace VFXGen.UEParity
{
    /// <summary>
    /// Program cards (gen: assets): an element whose cards follow keys that a piece of code computed.
    /// Port of the card_keys branch of the UE executor's place_element (tree_compile_agent.py, VFX_ASSET_SLOT):
    /// one mesh per card (a quad that faces the front camera, or a basic shape), every card plays its own
    /// location / rotation / scale keys with no motion block, and all cards share the element's material, built
    /// as for a plane. The code runs on the host (executor_godot/godot_exec/gen.py); run_trees.py --preset
    /// extended samples the keys at every frame and hands them over as a float32 file (meta.baked).
    /// </summary>
    public sealed partial class UeCompiler
    {
        /// <summary>Compiler flag asset_slot.</summary>
        public bool ASSET_SLOT;

        static readonly Dictionary<string, string> GEN_SHAPES = new Dictionary<string, string> {
            ["sphere"] = "Sphere", ["cube"] = "Cube", ["cone"] = "Cone", ["cylinder"] = "Cylinder" };

        static Dictionary<string, object> GenAsset(Dictionary<string, object> element)
        {
            foreach (var a in Py.L(Py.Get(element, "assets")).Select(Py.D))
            {
                var meta = Py.D(Py.Get(a, "meta"));
                if (Py.S(a, "kind") == "point_cache" && Py.S(meta, "format") == "card_keys" && Py.Truthy(Py.Get(meta, "gen_cards"))
                    && Py.Get(meta, "baked") != null)
                    return a;
            }
            return null;
        }

        /// <summary>False when the element carries no program cards. Otherwise item is the placed cards, or null
        /// when there is nothing to draw (the reason is in the report).</summary>
        bool TryPlaceGenCards(Dictionary<string, object> element, Dictionary<string, object> record, out Item item)
        {
            item = null;
            var asset = ASSET_SLOT ? GenAsset(element) : null;
            if (asset == null) return false;
            string eid = Py.S(element, "id");
            var baked = Py.D(Py.Get(Py.D(Py.Get(asset, "meta")), "baked"));
            string file = Py.S(baked, "file");
            int n = Py.I(baked, "n", 0), nf = Py.I(baked, "nf", 0);
            if (file == null || !File.Exists(file)) { Degrade(eid, $"the program cards file is missing: {file}"); return true; }
            var bytes = File.ReadAllBytes(file);
            if (n <= 0 || nf <= 0 || bytes.Length != n * nf * 9 * 4) { Degrade(eid, "the program cards asset holds no cards"); return true; }
            var data = new float[n * nf * 9];
            Buffer.BlockCopy(bytes, 0, data, 0, bytes.Length);
            var shapes = Py.L(Py.Get(baked, "shape"));
            var idx = Py.L(Py.Get(baked, "idx"));
            var life = Py.L(Py.Get(baked, "life"));
            var own = Py.L(Py.Get(baked, "own"));

            var carrier = Py.D(Py.L(Py.Get(element, "carriers"))[0]);
            var env = Py.D(Py.Get(Py.D(Py.Get(element, "phase")), "envelope"));
            var app = Py.D(Py.Get(carrier, "appearance"));
            var motionList = Motion(element);
            if (motionList.Count > 0)
                result.unityNotes.Add($"{eid}: motion is not applied to program cards: the cards follow their keys (as in UE)");
            string master = PickMaster(app, Py.S(carrier, "topology"));
            var p = TechniqueParams(carrier, env, motionList, "plane", out var st, out var lut, out var unm);
            foreach (var u in unm) Degrade(eid, $"appearance.technique {u} 未映射到 M_VFX_Tree");
            var mic = MakeMic(master, "MIC_" + eid, p, st, lut);
            var quad = Proc(UeGeometry.FacingQuad("quad_yz_v2"));
            item = new Item { genCards = true, motion = new List<object>() };
            for (int k = 0; k < n; k++)
            {
                string shape = k < shapes.Count ? Py.S(shapes[k], "plane") : "plane";
                var mesh = GEN_SHAPES.TryGetValue(shape, out var exp) ? Exported(exp) : quad;
                var keys = new double[nf][];
                for (int f = 0; f < nf; f++)
                {
                    var row = new double[9];
                    for (int c = 0; c < 9; c++) row[c] = data[(k * nf + f) * 9 + c];
                    keys[f] = row;
                }
                var a = new ActorSpec { name = $"gen_{eid}_{k:000}", mesh = mesh, mat = mic,
                                        loc = new V3(keys[0][0], keys[0][1], keys[0][2]), rot = new Rot(keys[0][3], keys[0][4], keys[0][5]),
                                        scale = new V3(keys[0][6], keys[0][7], keys[0][8]), keys = keys, keyStep = 1,
                                        castShadow = master == "opaque" };
                // UE: the first 256 cards get a material instance of their own with idx / life; the rest keep the defaults
                bool mine = k < own.Count && Py.Truthy(own[k]);
                var lf = mine && k < life.Count ? Py.Vec(life[k]) : null;
                a.props = new Dictionary<string, double> {
                    ["_CmIdx"] = mine && k < idx.Count ? Py.F(idx[k], 0.0) : 0.0,
                    ["_CmLife0"] = lf != null && lf.Length > 1 ? lf[0] : 0.0, ["_CmLife1"] = lf != null && lf.Length > 1 ? lf[1] : 3.0 };
                if (item.actor == null) item.actor = a; else item.extras.Add(a);
            }
            record["made"] = $"gen-cards x{n}"; record["master"] = master;
            result.programCards[eid] = n;
            return true;
        }
    }
}
