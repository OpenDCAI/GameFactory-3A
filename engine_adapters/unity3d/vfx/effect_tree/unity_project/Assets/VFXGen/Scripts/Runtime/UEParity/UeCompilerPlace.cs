using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;

namespace VFXGen.UEParity
{
    public sealed partial class UeCompiler
    {
        static readonly string[] JITTERLESS = { };

        ActorSpec Mesh(string name, MeshSpec mesh, MatSpec mat, V3 loc, Rot rot, double s) =>
            new ActorSpec { name = name, mesh = mesh, mat = mat, loc = loc, rot = rot, scale = new V3(s, s, s) };

        static MeshSpec Exported(string name) => new MeshSpec { exported = name };
        static MeshSpec Proc(MeshData d) => new MeshSpec { data = d };

        static List<object> Motion(Dictionary<string, object> element) => new List<object>(Py.L(Py.Get(element, "motion")));

        /// <summary>resolve_orientation.</summary>
        Dictionary<string, object> ResolveOrientation(Dictionary<string, object> cp, string eid)
        {
            var o = Py.D(Py.Get(cp, "orientation"));
            string fwd = Py.S(o, "forward");
            if (fwd == null)
            {
                if (Py.Truthy(Py.Get(cp, "orient_outward"))) fwd = "outward";
                else if (Py.Truthy(Py.Get(cp, "orient_inward"))) fwd = "inward";
                else if (Py.Truthy(Py.Get(cp, "orient_to_path"))) fwd = "path";
                else if (Py.Truthy(Py.Get(cp, "upright"))) fwd = "camera";
                else fwd = "fixed";
            }
            string up = Py.S(Py.Or(Py.Get(o, "up"), Py.Get(cp, "orient_up"), "fixed"));
            string pivot = Py.S(Py.Or(Py.Get(o, "pivot"), Py.Get(cp, "pivot"), "center"));
            var vf = new[] { "outward", "inward", "velocity", "path", "camera", "world_up", "fixed" };
            var vu = new[] { "world_up", "radial", "camera", "path", "fixed" };
            var vp = new[] { "center", "base", "tip" };
            if (!vf.Contains(fwd)) { Degrade(eid, $"orientation.forward 未知词 {fwd},退到默认"); fwd = "fixed"; }
            if (!vu.Contains(up)) { Degrade(eid, $"orientation.up 未知词 {up},退到默认"); up = "fixed"; }
            if (!vp.Contains(pivot)) { Degrade(eid, $"orientation.pivot 未知词 {pivot},退到默认"); pivot = "center"; }
            return new Dictionary<string, object> {
                ["forward"] = fwd, ["up"] = up, ["pivot"] = pivot,
                ["roll_deg"] = Py.F(Py.Has(o, "roll_deg") ? Py.Get(o, "roll_deg") : Py.Get(cp, "roll_deg"), 0.0),
                ["yaw_jitter_deg"] = Py.F(Py.Has(o, "yaw_jitter_deg") ? Py.Get(o, "yaw_jitter_deg") : Py.Get(cp, "yaw_random_deg"), 0.0),
                ["roll_jitter_deg"] = Py.F(Py.Has(o, "roll_jitter_deg") ? Py.Get(o, "roll_jitter_deg") : Py.Get(cp, "roll_random_deg"), 0.0),
                ["follow"] = Py.Has(o, "follow") ? Py.Truthy(Py.Get(o, "follow")) : true };
        }

        /// <summary>facing_to_orientation (FACING_V2).</summary>
        Dictionary<string, object> FacingToOrientation(Dictionary<string, object> carrier, Dictionary<string, object> cp, string eid)
        {
            string f = Py.S(Py.D(Py.Get(carrier, "bindings")), "facing");
            if (!EXEC_V2 || string.IsNullOrEmpty(f) || Py.Truthy(Py.Get(cp, "orientation"))) return cp;
            string fw = f == "velocity_aligned" ? "velocity" : (f == "camera_plane" || f == "camera_position") ? "camera" : null;
            if (fw == null) { Degrade(eid, $"bindings.facing={f} 未实现,按旧朝向"); return cp; }
            var c = Py.Clone(cp);
            c["orientation"] = new Dictionary<string, object> { ["forward"] = fw };
            return c;
        }

        /// <summary>agent_ext.spline_point on the polyline run_trees.py prepared (spawn params _poly200: a spline through
        /// any number of control points other than 4, extended preset only): the point at t and the direction there.</summary>
        static bool PolyPoint(Dictionary<string, object> tp, double t, out double[] p, out double[] d)
        {
            p = d = null;
            var poly = Py.L(Py.Get(tp, "_poly200"));
            if (poly.Count < 2) return false;
            t = Math.Min(Math.Max(t, 0.0), 1.0);
            int i = Math.Min((int)(t * (poly.Count - 1)), poly.Count - 2);
            double[] a = Py.Vec(poly[i]), b = Py.Vec(poly[i + 1]);
            if (a == null || b == null) return false;
            p = a; d = new[] { b[0] - a[0], b[1] - a[1], b[2] - a[2] };
            return true;
        }

        /// <summary>sample_topology_point: (point in tree metres, direction or null).</summary>
        static (double[] p, double[] d) SampleTopologyPoint(string topo, Dictionary<string, object> tp, double[] center, PyRandom rnd, int k, int n)
        {
            double cx = center[0], cy = center[1], cz = center[2];
            double t = (k + rnd.Random()) / Math.Max(n, 1);
            if (topo == "line")
            {
                var a = Py.Vec(Py.Get(tp, "from")) ?? new[] { cx - 1.0, cy, cz };
                var b = Py.Vec(Py.Get(tp, "to")) ?? new[] { cx + 1.0, cy, cz };
                var p = new double[3];
                for (int i = 0; i < 3; i++) p[i] = a[i] + (b[i] - a[i]) * t + (rnd.Random() - 0.5) * 0.03;
                return (p, new[] { b[0] - a[0], b[1] - a[1], b[2] - a[2] });
            }
            if (topo == "spline_trajectory" || topo == "sequential")
            {
                var cps = Py.L(Py.Get(tp, "control_points"));
                if (PolyPoint(tp, t, out var pp0, out var pd0)) return (pp0, pd0);
                if (cps.Count >= 4)
                {
                    var c4 = cps.Take(4).Select(c => Py.Vec(c)).ToList();
                    var p = UeGeometry.Bez(c4, t); var q = UeGeometry.Bez(c4, Math.Min(1.0, t + 0.01));
                    return (p, new[] { q[0] - p[0], q[1] - p[1], q[2] - p[2] });
                }
                var hx = Py.D(Py.Get(tp, "helix"));
                double r = Py.Has(hx, "radius") ? Py.F(hx, "radius", 0.5) : Py.F(tp, "radius", 0.5);
                double h = Py.F(hx, "height", 1.4), turns = Py.F(hx, "turns", 1.5);
                double a2 = 2 * Math.PI * turns * t;
                return (new[] { cx + r * Math.Cos(a2), cy + h * t, cz + r * Math.Sin(a2) },
                        new[] { -Math.Sin(a2), h / Math.Max(turns, 0.1), Math.Cos(a2) });
            }
            if (topo == "stroke_set" || topo == "bundle")
            {
                int ns = Math.Max(1, Py.I(tp, "strips", 5));
                int si = k % ns;
                var rs = new PyRandom(1000 + si);
                double spread = Py.Has(tp, "spread") ? Py.F(tp, "spread", 0.3) : Py.F(tp, "start_radius", 0.3);
                double a0 = 2 * Math.PI * si / ns + rs.Random() * 0.5;
                var start = new[] { cx + spread * 0.3 * Math.Cos(a0), cy, cz + spread * 0.3 * Math.Sin(a0) };
                var dvec = new[] { spread * Math.Cos(a0), 1.0, spread * Math.Sin(a0) };
                double L = Py.F(tp, "length", 1.2), nrm = Math.Sqrt(dvec.Sum(x => x * x));
                if (nrm == 0) nrm = 1.0;
                double u = rnd.Random();
                return (new[] { start[0] + dvec[0] / nrm * L * u, start[1] + dvec[1] / nrm * L * u, start[2] + dvec[2] / nrm * L * u }, dvec);
            }
            if (topo == "ring_stack")
            {
                int rings = Math.Max(1, Py.I(tp, "rings", 4)); int i = k % rings; double h = i / (double)Math.Max(rings - 1, 1);
                double rb = Py.Has(tp, "radius_bottom") ? Py.F(tp, "radius_bottom", 0.6) : Py.F(tp, "radius", 0.6);
                double rt = Py.Has(tp, "radius_top") ? Py.F(tp, "radius_top", 0) : rb * (1.0 - Py.F(tp, "taper", 0.0));
                double r = rb + (rt - rb) * h, a = 2 * Math.PI * rnd.Random();
                return (new[] { cx + r * Math.Cos(a), cy + Py.F(tp, "height", 1.0) * h, cz + r * Math.Sin(a) }, new[] { Math.Cos(a), 0.0, Math.Sin(a) });
            }
            if (topo == "torus")
            {
                double R = Py.F(tp, "radius", 0.8), tube = Py.Has(tp, "tube") ? Py.F(tp, "tube", 0) : R * 0.15;
                double th = 2 * Math.PI * rnd.Random(), ph = 2 * Math.PI * rnd.Random();
                double rr = R + tube * Math.Cos(ph);
                return (new[] { cx + rr * Math.Cos(th), cy + tube * Math.Sin(ph), cz + rr * Math.Sin(th) }, new[] { Math.Cos(th), 0.0, Math.Sin(th) });
            }
            if (topo == "mesh_surface" || topo == "skinned_surface")
            {
                var sfPts = Py.L(Py.Get(Py.D(Py.Get(tp, "_surface")), "pts"));
                if (sfPts.Count > 0)          // extended preset: points of the target's real surface (prepared on the host)
                {
                    var q = Py.Vec(sfPts[(int)(rnd.Random() * sfPts.Count) % sfPts.Count]);
                    var ax = Py.L(Py.Get(Py.D(Py.Get(tp, "_surface")), "axis"));
                    double dx = q[0] - Convert.ToDouble(ax[0]), dz = q[2] - Convert.ToDouble(ax[1]);
                    double dn = Math.Sqrt(dx * dx + dz * dz); if (dn == 0) dn = 1.0;
                    return (new[] { q[0], q[1], q[2] }, new[] { dx / dn, 0.0, dz / dn });
                }
                double a = 2 * Math.PI * rnd.Random(), y = 0.1 + 1.6 * rnd.Random(), r = y > 1.45 ? 0.22 : 0.2;
                return (new[] { r * Math.Cos(a), y, r * Math.Sin(a) }, new[] { Math.Cos(a), 0.0, Math.Sin(a) });
            }
            double rad = Py.F(tp, "radius", 0.5) * Math.Pow(rnd.Random(), 1.0 / 3.0);
            double th2 = 2 * Math.PI * rnd.Random(), ph2 = Math.Acos(2 * rnd.Random() - 1);
            var dd = new[] { Math.Sin(ph2) * Math.Cos(th2), Math.Cos(ph2), Math.Sin(ph2) * Math.Sin(th2) };
            return (new[] { cx + rad * dd[0], cy + rad * dd[1], cz + rad * dd[2] }, dd);
        }

        /// <summary>card_v2_params (CARD_MOTION_V2): motion block → points P9..P15 / OrbitCenter.</summary>
        (Dictionary<string, double[]> vecs, HashSet<string> used) CardV2Params(Dictionary<string, object> element, double[] centerUnity)
        {
            var mot = Py.ByTechnique(Py.Get(element, "motion"));
            var used = new HashSet<string>();
            var vel = new[] { 0.0, 0.0, 0.0 };
            double side = 0, radial = 0;
            if (mot.TryGetValue("velocity_direction", out var vd))
            {
                var d = Py.L(Py.Get(vd, "direction"));
                double sp = Py.F(vd, "speed", 1.0);
                if (d.Count == 3) for (int i = 0; i < 3; i++) vel[i] += Py.F(d[i]) * sp;
                vel[0] += Py.F(vd, "wind", 0.0);
                side = Py.F(vd, "side", 0.0); radial = Py.F(vd, "radial", 0.0);
                if (vel.Any(x => x != 0) || side != 0 || radial != 0) used.Add("velocity_direction");
            }
            V3 vUe = UeMath.UnityToUe(vel);
            double grav = mot.TryGetValue("force", out var fo) ? Py.F(fo, "gravity", 0.0) * 100.0 : 0.0;
            double drag = mot.TryGetValue("drag", out var dr) ? Py.F(dr, "strength", 0.0) : 0.0;
            double orbW = 0.0;
            var ctr = centerUnity;
            if (mot.TryGetValue("orbit", out var o))
            {
                ctr = Py.Vec(Py.Get(o, "center")) ?? centerUnity;
                orbW = 2.0 * Math.PI / Math.Max(Py.F(o, "period", 1.5), 0.05) * (Py.Truthy(Py.Get(o, "clockwise")) ? -1.0 : 1.0);
            }
            mot.TryGetValue("transform_curve", out var tc);
            tc = tc ?? new Dictionary<string, object>();
            orbW += Py.F(tc, "spin", 0.0) * 2.0 * Math.PI / 3.0;
            double pulse = Py.F(tc, "pulse", 0.0);
            var gr = Py.Get(tc, "grow") as Dictionary<string, object>;
            bool hasGr = gr != null && gr.Count > 0;
            double tum = mot.TryGetValue("tumble", out var tu) ? Py.F(tu, "rate", 0.0) * 2.0 * Math.PI : 0.0;
            if (grav != 0) used.Add("force");
            if (drag != 0) used.Add("drag");
            if (mot.ContainsKey("orbit")) used.Add("orbit");
            if (orbW != 0 || pulse != 0 || hasGr) used.Add("transform_curve");
            if (tum != 0) used.Add("tumble");
            V3 cUe = UeMath.UnityToUe(ctr);
            var env = Py.D(Py.Get(Py.D(Py.Get(element, "phase")), "envelope"));
            double tot = EnvTotal(env); if (tot == 0) tot = 3.0;
            int curve = CURVE_MODES.TryGetValue(Convert.ToString(Py.Get(env, "curve") ?? "", CultureInfo.InvariantCulture), out var cv) ? cv : 0;
            if (curve != 0) used.Add("phase.curve");
            string facing = Py.S(Py.D(Py.Get(Py.D(Py.L(Py.Get(element, "carriers")).FirstOrDefault()), "bindings")), "facing") ?? "";
            double faceMode = facing == "velocity_aligned" ? 1.0 : 0.0;
            var vecs = new Dictionary<string, double[]> {
                ["P14"] = new[] { (double)curve, tot, CARD_ENV_END ? 1.0 : 0.0 }, ["P15"] = new[] { faceMode, 2.0, 0.0 },
                ["P9"] = new[] { vUe.x, vUe.y, vUe.z }, ["P10"] = new[] { grav, drag, orbW },
                ["P11"] = new[] { tum, pulse, hasGr ? Py.F(gr, "from", 1.0) : 1.0 },
                ["P12"] = new[] { radial * 100.0, hasGr ? Py.F(gr, "duration", 1.5) : 0.0, side * 100.0 },
                ["P13"] = new[] { hasGr ? Py.F(gr, "delay", 0.0) : 0.0, hasGr ? Py.F(gr, "to", 1.0) : 1.0,
                                  Py.Truthy(Py.Get(element, "_orbit_trail")) ? 1.0 : 0.0 },
                ["OrbitCenter"] = new[] { cUe.x, cUe.y, cUe.z } };
            return (vecs, used);
        }

        /// <summary>resolve_mesh for the single-mesh branch (prim already aliased).</summary>
        MeshSpec ResolveMesh(string prim, Dictionary<string, object> cp, string eid)
        {
            if (prim.StartsWith("fbx:")) return Exported(FbxExportName(prim.Substring(4)));
            switch (prim)
            {
                case "arc": return Proc(UeGeometry.Arc($"arc_{eid}"));
                case "star": return Proc(UeGeometry.Star($"star_{eid}"));
                case "funnel": return Proc(UeGeometry.Funnel($"funnel_{eid}", twist: Py.F(cp, "twist", 0.0)));
                case "torus": return Proc(UeGeometry.Torus("torus_ring_v1"));
                case "hoop": return Proc(UeGeometry.Torus("torus_thin_v1", minor: 4.0, sides: 8));
                case "facing_quad": return Proc(UeGeometry.FacingQuad("quad_yz_v2"));
            }
            return Exported(PRIMITIVES.TryGetValue(prim, out var e) ? e : "Sphere");
        }

        /// <summary>Exported name of an imported FBX (import_fbx_mesh key rule).</summary>
        static string FbxExportName(string rel)
        {
            string stem = Path.GetFileNameWithoutExtension(rel);
            string parent = Path.GetFileName(Path.GetDirectoryName(rel.Replace('/', Path.DirectorySeparatorChar)));
            return "imp_" + ((stem == "model" || stem == "mesh" || stem == "scene") ? parent + "_" + stem : stem);
        }

        /// <summary>mesh_frame for an exported mesh: pre-rotation that makes long axis Z, thin axis X.</summary>
        (Rot pre, double halfLen, double baseGap) MeshFrame(string exportedName)
        {
            var info = assets.ExportedMesh(exportedName);
            var org = Py.Vec(Py.Get(info, "bounds_origin_cm")) ?? new[] { 0.0, 0.0, 0.0 };
            var ext = (Py.Vec(Py.Get(info, "bounds_extent_cm")) ?? new[] { 50.0, 50.0, 50.0 }).Select(x => Math.Max(x, 1e-3)).ToArray();
            int longI = 0; for (int i = 1; i < 3; i++) if (ext[i] > ext[longI]) longI = i;
            int thinI = 0; for (int i = 1; i < 3; i++) if (ext[i] < ext[thinI]) thinI = i;
            if (thinI == longI) thinI = (longI + 1) % 3;
            var axes = new[] { new V3(1, 0, 0), new V3(0, 1, 0), new V3(0, 0, 1) };
            // the export rounds to 1e-5; a "-0.0" there is a tiny negative in UE (Python: org < 0)
            double sign = (org[longI] < 0 || (org[longI] == 0 && double.IsNegative(org[longI]))) ? -1.0 : 1.0;
            Rot r = UeMath.MakeRotFromZX(axes[longI] * sign, axes[thinI]);
            // UE 5.7's negate_rotator behaves as the rotation inverse here (verified against the compile
            // reports: long axis lands on +Z), not as the componentwise negation its name suggests.
            return (UeMath.Inverse(r), ext[longI], Math.Max(ext[longI] - Math.Abs(org[longI]), 0.0));
        }

        static List<double> ColorPair(Dictionary<string, object> app, out string color, out string colorTo)
        {
            color = colorTo = null;
            foreach (var to in Py.L(Py.Get(app, "techniques")))
            {
                var tp = Py.D(Py.Get(Py.D(to), "params"));
                if (color == null && Py.Has(tp, "color")) color = Py.S(tp, "color");
                if (colorTo == null && Py.Has(tp, "color_to")) colorTo = Py.S(tp, "color_to");
            }
            var sh = Py.D(Py.Get(app, "params"));
            if (color == null && Py.Has(sh, "color")) color = Py.S(sh, "color");
            if (colorTo == null && Py.Has(sh, "color_to")) colorTo = Py.S(sh, "color_to");
            return null;
        }

        // ================================================================== dispatch
        Item PlaceElement(Dictionary<string, object> element, Dictionary<string, object> record)
        {
            string eid = Py.S(element, "id");
            var carrier = Py.D(Py.L(Py.Get(element, "carriers"))[0]);
            string car = Py.S(carrier, "topology");
            var sp = Py.D(Py.Get(element, "spawn"));
            var topo = Py.L(Py.Get(sp, "topology"));
            string topoT = topo.Count > 0 ? Py.S(Py.D(topo[0]), "technique") : "single_placement";
            var tparams = topo.Count > 0 ? Py.D(Py.Get(Py.D(topo[0]), "params")) : new Dictionary<string, object>();
            if (EXEC_V2 && TOPO_APPROX.ContainsKey(topoT ?? "") && (car == "mesh" || (car == "billboard" && topoT != "point_cache_form"))
                && Py.L(Py.Get(Py.D(Py.Get(tparams, "_surface")), "pts")).Count == 0)
                Degrade(eid, $"spawn.topology={topoT} {TOPO_APPROX[topoT]}");
            var pos = Py.Vec(Py.Or(Py.Get(tparams, "position"), Py.Get(tparams, "center"), null)) ?? new[] { 0.0, 1.0, 0.0 };
            V3 loc = UeMath.UnityToUe(pos, WORLD_SCALE_CM);
            var cpar = Py.D(Py.Get(carrier, "params"));
            double scale = Py.F(cpar, "scale", 0.5);
            var env = Py.D(Py.Get(Py.D(Py.Get(element, "phase")), "envelope"));
            var app = Py.D(Py.Get(carrier, "appearance"));
            var motionList = Motion(element);
            var mots = Py.ByTechnique(motionList);
            var assetsList = Py.L(Py.Get(element, "assets")).Select(Py.D).ToList();
            record["carrier"] = car; record["topology"] = topoT;

            // ---- ground decal (extended preset; UE checks it before every other branch): a box pointing down, 30 cm above
            // the position, whose material lands on the opaque surfaces inside it (UeDecal.shader)
            if (AGENT_EXT && car == "decal")
            {
                var dap = Py.D(Py.Get(app, "params"));
                var dtn = Py.ByTechnique(Py.L(Py.Get(app, "techniques")));
                string texRef = (dtn.TryGetValue("noise_mask", out var dnm) ? Py.S(dnm, "texture") : null)
                    ?? (dtn.TryGetValue("dissolve", out var dds) ? Py.S(dds, "texture") : null) ?? Py.S(cpar, "texture") ?? "bank:magic_circle";
                string texRes = assets.ResolveTextureRef(texRef, tag + "/" + eid, null);
                string texPath = texRes == null ? null : assets.StructPath(texRes);
                if (texPath == null || !File.Exists(texPath)) { Degrade(eid, $"decal texture {texRef} could not be loaded; the decal is not drawn"); return null; }
                double dA = Math.Max(Py.F(env, "appearance", 0), 0), dC = Math.Max(Py.F(env, "climax", 0), 0),
                       dS = Math.Max(Py.F(env, "sustain", 0), 0), dD = Math.Max(Py.F(env, "dissipation", 0), 0);
                if (dA + dC + dS + dD <= 0.0) { dA = 0.15; dC = 0.2; dS = 1.8; dD = 0.6; }
                double sizeM = Py.F(cpar, "size", Py.Has(cpar, "radius") && Py.Get(cpar, "radius") != null ? Py.F(cpar, "radius", 0.75) * 2.0 : 1.5);
                if (sizeM == 0.0) sizeM = 1.5;
                double half = Math.Max(sizeM * 100.0 / 2.0, 5.0), depth = Math.Max(60.0, half);
                var rgb = HexRgb(Py.S(dap, "color", "#ffb060") ?? "#ffb060");
                double PyOr0(Dictionary<string, object> d, string k, double dv) { double x = Py.F(d, k, dv); return x == 0.0 ? dv : x; }
                var dm = new MatSpec { name = "MIC_" + eid + "_decal", kind = MatKind.Decal, master = "decal", structTex = texPath };
                dm.vec["Tint"] = new[] { rgb[0] / 255.0, rgb[1] / 255.0, rgb[2] / 255.0, 0.0 };
                dm.vec["Env"] = new[] { Py.F(env, "start", 0.0), Math.Max(dA, 0.03), dC, dS };
                dm.vec["Shape"] = new[] { Math.Max(dD, 0.03), Py.F(cpar, "rotation", 0.0), Py.F(cpar, "rot_speed", 0.0), PyOr0(cpar, "expand_from", 1.0) };
                dm.vec["Level"] = new[] { PyOr0(dap, "intensity", 2.0), PyOr0(cpar, "opacity", 1.0), 0.0, 0.0 };
                var da = new ActorSpec { name = "decal_" + eid, mesh = Exported("Cube"), mat = dm, loc = new V3(loc.x, loc.y, Math.Max(loc.z, 0.0) + 30.0),
                    rot = new Rot(0.0, -90.0, Py.F(cpar, "yaw", 0.0)), scale = new V3(depth / 50.0, half / 50.0, half / 50.0) };
                RecordInstances(eid, new List<double[]> { pos });
                record["made"] = "decal"; record["size_m"] = sizeM;
                return new Item { actor = da, motion = motionList.Where(m => { string mt = Py.S(Py.D(m), "technique"); return mt == "transform_curve" || mt == "drift"; }).ToList() };
            }

            // ---- 0 program cards (UE: the card_keys branch comes before every carrier)
            if (TryPlaceGenCards(element, record, out var genItem)) return genItem;

            // ---- 1 six-way cards
            var sixAssets = assetsList.Where(a => Py.S(a, "kind") == "six_way_lightmap").ToList();
            if (car == "billboard" && (sixAssets.Count > 0 || Py.S(app, "lighting") == "six_way"))
            {
                if (sixAssets.Count == 0) { Degrade(eid, "lighting=six_way 但没有 six_way_lightmap 资产"); return null; }
                var meta = Py.D(Py.Get(sixAssets[0], "meta"));
                string folder = assets.RepoPath(Py.S(meta, "folder"));
                var members = Py.L(Py.Get(sixAssets[0], "members")).Select(x => Py.S(x)).ToList();
                var files = folder != null ? members.Select(m => Path.Combine(folder, m)).ToList() : new List<string>();
                string texA = files.FirstOrDefault(f => new[] { "_a.tga", "_a.png", "_p.tga", "_p.png" }.Any(s => f.ToLowerInvariant().EndsWith(s)));
                string texB = files.FirstOrDefault(f => new[] { "_b.tga", "_b.png", "_n.tga", "_n.png" }.Any(s => f.ToLowerInvariant().EndsWith(s)));
                if (files.Count == 1) texA = texB = files[0];
                if (texA == null || texB == null || !File.Exists(texA) || !File.Exists(texB))
                { Degrade(eid, $"six_way 两张 lightmap 找不到: {texA} / {texB}"); return null; }
                var rate = Py.D(Py.L(Py.Get(sp, "rates")).FirstOrDefault());
                int count = Py.I(rate, "count", 48);
                double radiusM = Py.F(tparams, "radius", 1.4);
                var center = Py.Vec(Py.Get(tparams, "center")) ?? new[] { 0.0, 1.5, 0.0 };
                double thick = Py.F(tparams, "thickness", 0.35);
                var rnd = new PyRandom(11);
                var pts = new List<V3>();
                for (int k = 0; k < count; k++)
                {
                    double px, py, pz;
                    if (topoT == "sphere" || topoT == "hemisphere" || topoT == "box")
                    {
                        double u = rnd.Random(), v = rnd.Random();
                        double th = 2 * Math.PI * u, ph = Math.Acos(2 * v - 1), rr = radiusM * Math.Pow(rnd.Random(), 1.0 / 3.0);
                        px = center[0] + rr * Math.Sin(ph) * Math.Cos(th);
                        py = center[1] + (topoT == "hemisphere" ? Math.Abs(rr * Math.Cos(ph)) : rr * Math.Cos(ph));
                        pz = center[2] + rr * Math.Sin(ph) * Math.Sin(th);
                    }
                    else
                    {
                        double a = 2.0 * Math.PI * (k + rnd.Random() * 0.6) / count;
                        double rr = radiusM + (rnd.Random() - 0.5) * thick;
                        px = center[0] + rr * Math.Cos(a); py = center[1] + rr * Math.Sin(a);
                        pz = center[2] + (rnd.Random() - 0.5) * thick * 0.6;
                    }
                    pts.Add(UeMath.UnityToUe(px, py, pz));
                }
                double start = Py.F(env, "start", 0.0), total = EnvTotal(env); if (total == 0) total = 3.0;
                double sizeCm = Py.F(cpar, "size", 1.1) * 100.0;
                var fb = (Py.S(meta, "flipbook", "8x8") ?? "8x8").ToLowerInvariant().Split('x');
                var core = Py.Vec(Py.Get(meta, "core_light_m")) ?? center;
                V3 coreCm = UeMath.UnityToUe(core);
                var torch = Py.Vec(Py.Get(meta, "torch_dir")) ?? new[] { 0.15, -1.0, 0.0 };
                V3 torchUe = UeMath.UnityToUe(torch, 1.0);
                double tumble = Py.F(mots.TryGetValue("tumble", out var tm) ? tm : null, "speed", 0.35);
                double drift = Py.F(mots.TryGetValue("turbulence", out var tb) ? tb : null, "strength", 0.06) * 100.0;
                var mat = new MatSpec { name = "MIC_" + eid, kind = MatKind.SixWay, master = "sixway", texA = texA, texB = texB };
                mat.vec["P4"] = new[] { start, total, 0.0 };
                mat.vec["P5"] = new[] { sizeCm, drift, tumble };
                mat.vec["P6"] = new[] { Py.F(meta, "core_light_radius_m", 2.2) * 100.0, 1.0, 0.0 };
                mat.vec["P7"] = new[] { double.Parse(fb[0]), double.Parse(fb[1]), Py.F(meta, "fps", 18) };
                mat.vec["TorchDirWS"] = new[] { torchUe.x, torchUe.y, torchUe.z };
                mat.vec["TorchColor"] = Py.Vec(Py.Get(meta, "torch_color")) ?? new[] { 2.4, 1.1, 0.35 };
                mat.vec["CoreCenterWS"] = new[] { coreCm.x, coreCm.y, coreCm.z };
                mat.vec["CoreColor"] = Py.Vec(Py.Get(meta, "core_color")) ?? new[] { 1.6, 2.6, 5.0 };
                mat.vec["AmbientColor"] = Py.Vec(Py.Get(meta, "ambient")) ?? new[] { 0.10, 0.11, 0.14 };
                record["made"] = $"sixway-cards x{count}";
                return new Item { actor = Mesh("cards_" + eid, Proc(UeGeometry.PointCloud("cards_" + eid, pts)), mat, new V3(0, 0, 0), Rot.Zero, 1.0) };
            }

            // ---- 2 surface point forms (pcache / SDF)
            var formAssets = assetsList.Where(a => (Py.S(a, "kind") == "point_cache" || Py.S(a, "kind") == "texture") &&
                (Py.S(Py.D(Py.Get(a, "meta")), "format") == "unity_pcache" || Py.S(Py.D(Py.Get(a, "meta")), "format") == "unity_vf_sdf")).ToList();
            if (car == "billboard" && (topoT == "point_cache_form" || formAssets.Count > 0))
            {
                if (formAssets.Count == 0) { Degrade(eid, "point_cache_form 但没有可读的 pcache / sdf 资产"); return null; }
                var meta = Py.D(Py.Get(formAssets[0], "meta"));
                string src = assets.RepoPath(Py.S(meta, "file"));
                if (src == null || !File.Exists(src)) { Degrade(eid, $"形态资产文件不存在: {src}"); return null; }
                string fmt = Py.S(meta, "format");
                var center = Py.Vec(Py.Get(meta, "center_m")) ?? new[] { 0.0, 0.0, 0.0 };
                double rotY = Py.F(meta, "rotate_y_deg", 0.0), box = Py.F(meta, "box_size_m", 4.0);
                int maxPts = Py.I(meta, "max_points", 20000);
                var rate0 = Py.D(Py.L(Py.Get(sp, "rates")).FirstOrDefault());
                int want = Py.I(rate0, "count", 0);
                if (want > 0) maxPts = Math.Min(maxPts, want);
                List<double[]> local = fmt == "unity_vf_sdf"
                    ? SdfSurfacePoints(src, box, Py.F(meta, "shell", 0.03), maxPts)
                    : LoadPcache(src, maxPts);
                var pts = new List<V3>();
                foreach (var p in local)
                {
                    var q = rotY != 0 ? RotateYDeg(p, rotY) : p;
                    pts.Add(UeMath.UnityToUe(q[0] + center[0], q[1] + center[1], q[2] + center[2]));
                }
                double zmin = pts.Count > 0 ? pts.Min(p => p.z) : 0.0, zr = pts.Count > 0 ? Math.Max(pts.Max(p => p.z) - zmin, 1.0) : 1.0;
                if (CARD_LOWEST) zmin -= 1.0;
                ColorPair(app, out var col, out var colTo);
                LutSpec lut = col != null ? new LutSpec { c0 = HexRgb(col), c1 = HexRgb(colTo ?? col) } : new LutSpec { file = "lut_fire.png" };
                var gather = Py.Vec(Py.Get(meta, "gather_from_m"));
                V3 gatherCm = gather != null ? UeMath.UnityToUe(gather) : new V3(0, 0, 0);
                double start = Py.F(env, "start", 0.0);
                mots.TryGetValue("gather_scatter", out var gs);
                double gatherDur = Py.F(gs, "duration", 1.5), spread = Py.F(gs, "spread", 0.8);
                if (gs == null) { gatherDur = 0.05; spread = 0.0; start = -5.0; }
                // UE extended (agent2, _pcache_env_vecs): the cards follow the element's envelope; a tree that names no
                // curve (ease_out) gets the constant window. Without gather_scatter the window starts at the element's
                // start here. UE leaves its start at -5 s there, so its window is over before the clip begins and the
                // cards never show.
                Dictionary<string, double[]> pcEnv = null;
                if (AGENT_EXT)
                {
                    int pcCurve = CURVE_MODES.TryGetValue(Convert.ToString(Py.Get(env, "curve") ?? "", CultureInfo.InvariantCulture), out var pcv) ? pcv : 0;
                    double pcTot = EnvTotal(env); if (pcTot == 0) pcTot = 3.0;
                    pcEnv = new Dictionary<string, double[]> { ["P14"] = new[] { pcCurve != 0 ? (double)pcCurve : 1.0, pcTot, 1.0 } };
                    if (gs == null) start = Py.F(env, "start", 0.0);
                }
                double jitter = Py.F(mots.TryGetValue("turbulence", out var tu) ? tu : null, "strength", 0.03) * 100.0;
                double sizeCm = Py.F(cpar, "size", 0.06) * 100.0;
                double intensity = Py.F(Py.D(Py.Get(app, "params")), "intensity", 1.0) * 3.0;
                mots.TryGetValue("velocity_direction", out var vd);
                double rise = (Py.F(vd, "up", 0.0) - Py.F(vd, "down", 0.0)) * 100.0;
                double life = Py.F(rate0, "lifetime", 1.2);
                double wander = Py.F(tu, "strength", 0.0) * 60.0;
                string gmode = gs != null ? Convert.ToString(Py.Get(gs, "mode") ?? "gather", CultureInfo.InvariantCulture) : "gather";
                double scatter = (gmode == "scatter" || gmode == "disperse" || gmode == "dissolve") ? 1.0 : 0.0;
                var mat = MakePointsMic("additive", "MIC_" + eid, lut, new[] { start, gatherDur, spread }, scatter,
                    new[] { sizeCm, jitter, 0.15 }, new[] { Py.F(meta, "fade_bottom", 0.12), zmin, zr }, gatherCm, intensity,
                    rise != 0.0 ? new[] { rise, life, wander } : new[] { 0.0, 1.0, 0.0 }, null, null, pcEnv);
                record["made"] = $"points x{pts.Count}";
                return new Item { actor = Mesh("points_" + eid, Proc(UeGeometry.PointCloud("points_" + eid, pts)), mat, new V3(0, 0, 0), Rot.Zero, 1.0) };
            }

            // ---- 3 lightning strips
            if (car == "strip" && (topoT == "line" || topoT == "mesh_surface"))
            {
                var rnd = new PyRandom(9);
                int nBolts = Py.I(tparams, "bolts", 5);
                var pairs = new List<(V3 a, V3 b)>();
                if (topoT == "line")
                {
                    var a = Py.Vec(Py.Get(tparams, "from")) ?? new[] { -0.5, 1.0, 0.0 };
                    var b = Py.Vec(Py.Get(tparams, "to")) ?? new[] { 0.5, 1.5, 0.0 };
                    double ts = Py.F(tparams, "to_spread", 0.0), fs = Py.F(tparams, "from_spread", 0.0);
                    for (int k = 0; k < nBolts; k++)
                    {
                        var aa = new double[3]; var bb = new double[3];
                        for (int i = 0; i < 3; i++) aa[i] = a[i] + fs * (2.0 * rnd.Random() - 1.0);
                        for (int i = 0; i < 3; i++) bb[i] = b[i] + ts * (2.0 * rnd.Random() - 1.0);
                        if (ts > 0 && Py.Truthy(Py.Get(tparams, "to_on_sphere")))
                        {
                            var d = new[] { bb[0] - b[0], bb[1] - b[1], bb[2] - b[2] };
                            double n = Math.Sqrt(d.Sum(x => x * x)); if (n == 0) n = 1.0;
                            for (int i = 0; i < 3; i++) bb[i] = b[i] + d[i] / n * ts;
                        }
                        pairs.Add((UeMath.UnityToUe(aa), UeMath.UnityToUe(bb)));
                    }
                }
                else
                {
                    var pc = assetsList.FirstOrDefault(x => Py.S(x, "kind") == "point_cache" && Py.Truthy(Py.Get(Py.D(Py.Get(x, "meta")), "file")));
                    if (pc == null) { Degrade(eid, "mesh_surface 闪电缺 point_cache 资产"); return null; }
                    var metaPc = Py.D(Py.Get(pc, "meta"));
                    var ptsU = LoadPcache(assets.RepoPath(Py.S(metaPc, "file")), 4000);
                    var c0 = Py.Vec(Py.Get(metaPc, "center_m")) ?? new[] { 0.0, 0.0, 0.0 };
                    var sfPairs = Py.L(Py.Get(Py.D(Py.Get(tparams, "_surface")), "pts"));
                    if (sfPairs.Count > 0) { ptsU = sfPairs.Select(o => Py.Vec(o)).ToList(); c0 = new[] { 0.0, 0.0, 0.0 }; }   // world points of the target's surface
                    double dmin = Py.F(tparams, "pair_dist_min", 0.25), dmax = Py.F(tparams, "pair_dist_max", 0.7);
                    int tries = 0;
                    while (pairs.Count < nBolts && tries < 600)
                    {
                        tries++;
                        var p1 = ptsU[(int)rnd.RandRange(ptsU.Count)];
                        var p2 = ptsU[(int)rnd.RandRange(ptsU.Count)];
                        double d = Math.Sqrt(Enumerable.Range(0, 3).Sum(i => (p1[i] - p2[i]) * (p1[i] - p2[i])));
                        if (dmin <= d && d <= dmax)
                            pairs.Add((UeMath.UnityToUe(p1[0] + c0[0], p1[1] + c0[1], p1[2] + c0[2]),
                                       UeMath.UnityToUe(p2[0] + c0[0], p2[1] + c0[1], p2[2] + c0[2])));
                    }
                }
                string master = PickMaster(app, car);
                var p = TechniqueParams(carrier, env, motionList, "strip", out var st, out var lut, out var unm);
                p.P[4][2] = 0.0; p.P[3][0] = 0.0;
                if (p.P[5][2] == 0.0) p.P[5][2] = 12.0;
                foreach (var u in unm) Degrade(eid, $"appearance.technique {u} 未映射到 M_VFX_Tree");
                double width = Py.F(tparams, "width", 0.05) * 100.0;
                var item = new Item();
                for (int k = 0; k < pairs.Count; k++)
                {
                    var pk = p.Clone();
                    pk.P[2][2] = 0.17 * k;
                    var mic = MakeMic(master, $"MIC_{eid}_{k}", pk, st, lut);
                    var mesh = UeGeometry.Lightning($"bolt_{eid}_{k:00}", pairs[k].a, pairs[k].b, width,
                        Py.F(tparams, "jag", 0.22), 5, Py.I(tparams, "branches", 2), k * 7 + 3);
                    var a = Mesh($"bolt_{eid}_{k}", Proc(mesh), mic, new V3(0, 0, 0), Rot.Zero, 1.0);
                    if (item.actor == null) item.actor = a; else item.extras.Add(a);
                }
                if (item.actor == null) { Degrade(eid, "闪电没有可用的端点对"); return null; }
                record["made"] = $"lightning x{pairs.Count}";
                return item;
            }

            // ---- 4 helix ribbon
            if (car == "strip" && topoT == "spline_trajectory" && Py.Truthy(Py.Get(tparams, "helix")))
            {
                var hx = Py.D(Py.Get(tparams, "helix"));
                var hc = Py.Vec(Py.Get(tparams, "center")) ?? new[] { 0.0, 0.0, 0.0 };
                var mesh = UeGeometry.Helix($"helix_{eid}", Py.F(hx, "radius", 0.4) * 100.0, Py.F(hx, "height", 1.8) * 100.0,
                    Py.F(hx, "turns", 2.5), Py.F(hx, "width", 0.1) * 100.0, Py.I(hx, "segs", 160), Py.F(hx, "taper", 0.0));
                string master = PickMaster(app, car);
                var p = TechniqueParams(carrier, env, motionList, "strip", out var st, out var lut, out var unm);
                foreach (var u in unm) Degrade(eid, $"appearance.technique {u} 未映射到 M_VFX_Tree");
                p.P[3][0] = 0.0; p.CapKill = 0.0;
                if (mots.TryGetValue("reveal_progress", out var rv))
                {
                    string m = Py.S(rv, "mode");
                    p.P[4][2] = (m == "dissolve" || m == "disappear" || m == "vanish") ? 2.0 : 3.0;
                    double rise = Py.F(env, "appearance", 0.0) + Py.F(env, "climax", 0.0);
                    if (rise > 0) p.P[4][1] = rise;
                }
                if (p.P[0][0] == 0.0 && p.P[0][1] == 0.0) p.P[0][0] = -0.6;
                var mic = MakeMic(master, "MIC_" + eid, p, st, lut);
                record["made"] = "helix-ribbon";
                return new Item { actor = Mesh("helix_" + eid, Proc(mesh), mic, UeMath.UnityToUe(hc), Rot.Zero, 1.0), motion = motionList };
            }

            // ---- 5 bezier stream / sheet
            if (car == "strip" && topoT == "spline_trajectory" && Py.Truthy(Py.Get(tparams, "control_points")))
            {
                var cps = Py.L(Py.Get(tparams, "control_points")).Select(c => UeMath.UnityToUe(Py.Vec(c))).ToList();
                List<V3> poly = null;                    // extended preset: a ribbon through any number of points (run_trees.py prepares the curve)
                if (AGENT_EXT && cps.Count >= 2 && cps.Count != 4)
                {
                    poly = Py.L(Py.Get(tparams, "_poly120")).Select(c => UeMath.UnityToUe(Py.Vec(c))).ToList();
                    if (poly.Count < 2) poly = null;
                }
                if (poly == null && cps.Count != 4) { Degrade(eid, $"spline_trajectory 需要 4 个控制点,给了 {cps.Count}"); return null; }
                double width = Py.F(tparams, "width", 0.25) * 100.0;
                double uRep = Py.F(tparams, "u_repeat", 1.0), jag = Py.F(tparams, "jag", 0.0);
                int jagSeed = Py.I(tparams, "jag_seed", 0);
                string rmode = mots.TryGetValue("reveal_progress", out var rv) ? Py.S(rv, "mode") : null;
                bool unroll = rmode == "unroll" || rmode == "sheet" || rmode == "sweep";
                bool hasReveal = mots.ContainsKey("reveal_progress");
                if (AGENT_EXT && hasReveal)
                {
                    string rdir = Convert.ToString(Py.Get(rv, "direction") ?? "", System.Globalization.CultureInfo.InvariantCulture);
                    if (rdir == "reverse" || rdir == "end_to_start")     // control points reversed = U reversed: the reveal sweeps from the other end
                    {
                        cps.Reverse();
                        poly?.Reverse();
                    }
                }
                Func<double, double> wc1 = unroll ? (Func<double, double>)(t => 1.0) : (t => 0.55 + 0.9 * t);
                var mesh = poly != null ? UeGeometry.PolylineRibbon($"stream_{eid}", poly, width, wc1, uRep)
                                        : UeGeometry.BezierRibbon($"stream_{eid}", cps, width, 120, wc1, uRep, jag, jagSeed);
                string master = PickMaster(app, car);
                var p = TechniqueParams(carrier, env, motionList, "strip", out var st, out var lut, out var unm);
                p.P[4][2] = unroll ? 4.0 : (hasReveal ? 3.0 : 0.0);
                double rise = Py.F(env, "appearance", 0.0) + Py.F(env, "climax", 0.0);
                if (rise > 0 && hasReveal) p.P[4][1] = rise;
                p.P[3][0] = 0.0;
                if (p.P[0][0] == 0.0 && p.P[0][1] == 0.0 && !unroll) p.P[0][0] = -0.9;
                if (AGENT_EXT && !unroll && mots.TryGetValue("flow_along_spline", out var fsp))     // the flow speed written in the tree
                {
                    double fs = Py.F(fsp, "speed", 0.9);
                    p.P[0][0] = -(fs != 0.0 ? fs : 0.9);
                }
                if (!unroll) p.P[1][1] = Math.Min(p.P[1][1], 0.12);
                foreach (var u in unm) Degrade(eid, $"appearance.technique {u} 未映射到 M_VFX_Tree");
                var mic = MakeMic(master, "MIC_" + eid, p, st, lut);
                var item = new Item { actor = Mesh("stream_" + eid, Proc(mesh), mic, new V3(0, 0, 0), Rot.Zero, 1.0) };
                if (!unroll && Py.I(tparams, "layers", 2) >= 2)
                {
                    var mesh2 = poly != null ? UeGeometry.PolylineRibbon($"stream_{eid}_b", poly, width * 0.45, t => 0.6 + 0.6 * t, uRep)
                                             : UeGeometry.BezierRibbon($"stream_{eid}_b", cps, width * 0.45, 120, t => 0.6 + 0.6 * t, uRep, jag, jagSeed + 1);
                    item.extras.Add(Mesh("stream_b_" + eid, Proc(mesh2), mic, new V3(0, 0, 0), Rot.Zero, 1.0));
                }
                record["made"] = unroll ? "sheet-unroll" : $"bezier-stream x{1 + item.extras.Count}";
                if (AGENT_EXT)                           // strips take motion too (the reveal stays in the material), about their own centre
                {
                    item.motion = motionList.Where(m => Py.S(Py.D(m), "technique") != "reveal_progress").ToList();
                    var pp = poly ?? cps;
                    item.pivotCm = new V3(pp.Sum(q => q.x) / pp.Count, pp.Sum(q => q.y) / pp.Count, pp.Sum(q => q.z) / pp.Count);
                }
                return item;
            }

            // ---- 6 VAT bundle
            var vatAssets = assetsList.Where(a => Py.S(a, "kind") == "vat_bundle").ToList();
            bool hasVatMotion = motionList.Any(m => Py.S(Py.D(m), "technique") == "vat_baked");
            if (car == "mesh" && (vatAssets.Count > 0 || hasVatMotion))
            {
                string reff = vatAssets.Count > 0 ? Py.S(vatAssets[0], "ref", "goo_vat_local") : "goo_vat_local";
                bool fluid = reff != null && reff.StartsWith("fluid:");
                if (!fluid && !VAT_BANK.ContainsKey(reff ?? "")) { Degrade(eid, $"vat_bundle {reff} 在本地资产库里没有,也没有替身"); return null; }
                double rcm = fluid ? 180.0 : (VAT_BANK[reff] ?? 60.0);
                double s = Math.Max(0.3, scale * 100.0 / rcm);
                var a = Mesh("vat_" + eid, new MeshSpec { vatRef = reff }, new MatSpec { name = "VAT_" + reff, kind = MatKind.Vat, assetRef = reff },
                    loc, new Rot(0.0, 0.0, Py.F(cpar, "yaw_deg", 0.0)), s);
                a.castShadow = true;
                if (fluid) FluidParams(a.mat, reff.Substring(6), element, carrier, motionList, record);
                record["made"] = "vat-mesh";
                var vit = new Item { actor = a, motion = motionList.Where(m => Py.S(Py.D(m), "technique") != "vat_baked").ToList() };
                // CARD_ENV_END: a one-shot envelope gives the (non-fluid) VAT mesh its lifetime window
                var envV = Py.D(Py.Get(Py.D(Py.Get(element, "phase")), "envelope"));
                double stV = Py.F(envV, "start", 0.0), totV = EnvTotal(envV);
                if (CARD_ENV_END && !fluid && Py.F(envV, "cycle", 0.0) <= 0.0 && totV > 0.0
                    && (stV > 0.03 || stV + totV < N_FRAMES / (double)FPS - 0.05))
                {
                    vit.windows = new List<double[]> { new[] { stV, stV + totV } };
                    record["vat_window"] = new List<object> { Math.Round(stV, 3), Math.Round(stV + totV, 3) };
                }
                return vit;
            }

            // ---- 7 generated prop mesh
            var genAssets = assetsList.Where(a => Py.S(a, "kind") == "mesh" || Py.S(a, "kind") == "generated_mesh").ToList();
            if (car == "mesh" && topoT == "single_placement" && genAssets.Count > 0)
            {
                string reff = Py.S(genAssets[0], "ref");
                var ginfo = assets.GenMesh(reff);
                var exp = assets.ExportedMesh("gen_" + reff);
                if (ginfo == null || exp == null) Degrade(eid, $"生成道具不可用({reff}),退回基元 mesh");
                else
                {
                    bool keep = Py.Has(Py.D(Py.Get(app, "params")), "keep_asset_material")
                        ? Py.Truthy(Py.Get(Py.D(Py.Get(app, "params")), "keep_asset_material")) : true;
                    MatSpec mic;
                    if (!keep)
                    {
                        var p = TechniqueParams(carrier, env, motionList, "mesh", out var st, out var lut, out _);
                        mic = MakeMic(PickMaster(app, car), "MIC_" + eid, p, st, lut);
                    }
                    else mic = new MatSpec { name = "asset_" + reff, kind = MatKind.AssetLit, assetRef = reff };
                    var ext = Py.Vec(Py.Get(exp, "bounds_extent_cm"));
                    var org = Py.Vec(Py.Get(exp, "bounds_origin_cm"));
                    double longest = 2.0 * Math.Max(Math.Max(ext[0], ext[1]), Math.Max(ext[2], 1e-3));
                    double s = Py.F(cpar, "scale", scale) * 100.0 / longest;
                    var rot = new Rot(Py.F(cpar, "roll_deg", 0.0), Py.F(cpar, "pitch_deg", 0.0), Py.F(cpar, "yaw_deg", 0.0));
                    V3 place = loc;
                    if (Py.Truthy(Py.Get(cpar, "ground")))
                    {
                        double bminZ = org[2] - ext[2];
                        place = new V3(loc.x, loc.y, loc.z - bminZ * s);
                    }
                    var a = Mesh("gen_" + eid, Exported("gen_" + reff), mic, place, rot, s);
                    a.castShadow = keep;
                    record["made"] = "gen-mesh";
                    return new Item { actor = a, motion = motionList };
                }
            }

            // ---- 8 single primitive mesh
            if (car == "mesh" && topoT == "single_placement")
                return PlaceSingleMesh(element, carrier, cpar, app, env, sp, motionList, mots, loc, pos, scale, record);

            // ---- 9 strand bundle (>= 8 strips)
            if (car == "strip" && topoT == "bundle" && Py.I(tparams, "strips", 0) >= 8)
            {
                int nStr = Py.I(tparams, "strips", 30);
                double spread = Py.F(tparams, "spread", 0.25), length = Py.F(tparams, "length", 1.6);
                var center = Py.Vec(Py.Get(tparams, "center")) ?? new[] { 0.0, 1.2, 0.0 };
                double width = Py.F(tparams, "width", 0.035) * 100.0;
                var rnd = new PyRandom(3);
                string master = PickMaster(app, car);
                var techs = Py.L(Py.Get(app, "techniques")).Select(t => Py.S(Py.D(t), "technique")).ToList();
                var p = TechniqueParams(carrier, env, motionList, "strip", out var st, out var lut, out var unm);
                p.P[3][0] = 0.0;
                string rvm = mots.TryGetValue("reveal_progress", out var rv) ? Py.S(rv, "mode") : null;
                p.P[4][2] = (rvm == "dissolve" || rvm == "disappear" || rvm == "vanish") ? 2.0 : 3.0;
                double rise = Py.F(env, "appearance", 0.0) + Py.F(env, "climax", 0.0);
                if (rise > 0) p.P[4][1] = rise;
                if (p.P[0][0] == 0.0 && p.P[0][1] == 0.0) p.P[0][0] = 0.35;
                if (techs.Contains("iridescent")) { lut = new LutSpec { rainbow = true }; unm.RemoveAll(u => u == "iridescent"); }
                foreach (var u in unm) Degrade(eid, $"appearance.technique {u} 未映射到 M_VFX_Tree");
                var mics = new List<MatSpec>();
                for (int g = 0; g < 4; g++)
                {
                    var pg = p.Clone(); pg.P[2][2] = 0.25 * g;
                    mics.Add(MakeMic(master, $"MIC_{eid}_{g}", pg, st, lut));
                }
                var bse = new[] { new[] { -length * 0.5, -0.25, 0.0 }, new[] { -length * 0.15, 0.35, 0.15 },
                                  new[] { length * 0.15, -0.35, -0.15 }, new[] { length * 0.5, 0.25, 0.0 } };
                var item = new Item();
                for (int k = 0; k < nStr; k++)
                {
                    var cps = new List<V3>();
                    for (int j = 0; j < 4; j++)
                    {
                        double jit = spread * (0.4 + 0.6 * j / 3.0);
                        double x = center[0] + bse[j][0] + (rnd.Random() - 0.5) * jit;
                        double y = center[1] + bse[j][1] + (rnd.Random() - 0.5) * jit;
                        double z = center[2] + bse[j][2] + (rnd.Random() - 0.5) * jit;
                        cps.Add(UeMath.UnityToUe(x, y, z));
                    }
                    var mesh = UeGeometry.BezierRibbon($"strand_{eid}_{k:00}", cps, width * (0.7 + 0.6 * rnd.Random()), 48,
                        t => 0.4 + 0.6 * Math.Sin(Math.PI * t));
                    var a = Mesh($"strand_{eid}_{k:00}", Proc(mesh), mics[k % 4], new V3(0, 0, 0), Rot.Zero, 1.0);
                    if (item.actor == null) item.actor = a; else item.extras.Add(a);
                }
                var ownTc = motionList.Where(m => Py.S(Py.D(m), "technique") == "transform_curve").ToList();
                item.motion = ownTc.Count > 0 ? ownTc : new List<object> { new Dictionary<string, object> {
                    ["technique"] = "transform_curve", ["params"] = new Dictionary<string, object> { ["spin"] = 0.12 } } };
                record["made"] = $"strand-bundle x{nStr}";
                return item;
            }

            // ---- 10 other strips: arc meshes
            if (car == "strip")
            {
                string master = PickMaster(app, car);
                var p = TechniqueParams(carrier, env, motionList, "arc", out var st, out var lut, out var unm);
                if (p.P[0][0] == 0.0 && p.P[0][1] == 0.0) p.P[0][0] = 0.6;
                foreach (var u in unm) Degrade(eid, $"appearance.technique {u} 未映射到 M_VFX_Tree");
                var mic = MakeMic(master, "MIC_" + eid, p, st, lut);
                int count = Py.I(tparams, "strips", topoT == "bundle" ? 5 : topoT == "stroke_set" ? 3 : 1);
                double length = Py.F(tparams, "length", 0.6);
                double radius0 = Py.Has(tparams, "start_radius") ? Py.F(tparams, "start_radius", 0.5) : Py.F(tparams, "radius", 0.5);
                var mesh = UeGeometry.Arc($"strip_{eid}", radius0 * WORLD_SCALE_CM * 0.9, Math.Max(6.0, length * 22.0), -70.0, 70.0, 48);
                var par = RelationPoints(element, count);
                if (par != null) { par = par.Take(24).ToList(); count = par.Count; }
                var item = new Item { motion = motionList };
                var locs = new List<double[]>();
                for (int k = 0; k < count; k++)
                {
                    double yaw = 360.0 * k / Math.Max(count, 1) + 17.0 * k;
                    var rot = new Rot(0.0, yaw, 25.0 * Math.Sin(k * 1.7));   // unreal.Rotator(roll, pitch, yaw) positional
                    V3 lk = loc;
                    if (par != null) { lk = UeMath.UnityToUe(par[k], WORLD_SCALE_CM); locs.Add(par[k]); }
                    var a = Mesh($"strip_{eid}_{k}", Proc(mesh), mic, lk, rot, 1.0);
                    if (item.actor == null) item.actor = a; else item.extras.Add(a);
                }
                RecordInstances(eid, locs.Count > 0 ? locs : new List<double[]> { pos });
                record["made"] = $"strip-mesh x{count}";
                return item;
            }

            // ---- 11 point light
            if (car == "light")
            {
                double raw = Py.F(cpar, "intensity", 3000.0);
                double cd = Math.Max(0.8, Math.Min(raw / 2000.0, 4.0));
                string col = Py.S(Py.D(Py.Get(app, "params")), "color");
                RecordInstances(eid, new List<double[]> { pos });
                var light = new LightSpec { cd = cd, rgb = col != null ? HexRgb(col) : null, radiusCm = Py.F(cpar, "_radius_cm", 220.0),
                    start = Py.F(env, "start", 0.0), appearance = Py.F(env, "appearance", 0.1), total = EnvTotal(env),
                    dissipation = Py.F(env, "dissipation", 0.1), peak = cd };
                record["made"] = "PointLight";
                return new Item { actor = new ActorSpec { name = "light_" + eid, light = light, loc = loc, rot = Rot.Zero } };
            }

            // ---- 12 billboard cards
            string reuse = Py.S(Py.Or(Py.Get(cpar, "reuse"), Py.Get(Py.D(Py.Get(element, "params")), "reuse"), null));
            if (car == "billboard" && reuse != "library")
                return PlaceCards(element, carrier, cpar, app, env, sp, tparams, topoT, mots, record);

            if (car == "billboard" || car == "strip")
            {
                Degrade(eid, $"{car}/{topoT} 库检索(Niagara 整包)在 Unity 侧不可复刻");
                return null;
            }

            // ---- 14 ring stack
            if (car == "mesh" && topoT == "ring_stack")
                return PlaceRingStack(element, carrier, cpar, app, env, tparams, motionList, record);

            // ---- 15 mesh particles
            if (car == "mesh" && (new[] { "sphere", "hemisphere", "arc_circle", "cone", "torus", "box", "sequential" }.Contains(topoT)
                                  || (EXEC_V2 && (TOPO_EXTRA.Contains(topoT) || topoT == "cylinder"))))
                return PlaceMeshParticles(element, carrier, cpar, app, env, sp, tparams, topoT, motionList, mots, record);

            Degrade(eid, $"载体 {car} / 拓扑 {topoT} v0 不处理");
            return null;
        }

        // ------------------------------------------------------------------ 8
        Item PlaceSingleMesh(Dictionary<string, object> element, Dictionary<string, object> carrier, Dictionary<string, object> cpar,
            Dictionary<string, object> app, Dictionary<string, object> env, Dictionary<string, object> sp, List<object> motionList,
            Dictionary<string, Dictionary<string, object>> mots, V3 loc, double[] pos, double scale, Dictionary<string, object> record)
        {
            string eid = Py.S(element, "id");
            string primRaw = Py.S(cpar, "primitive", "sphere") ?? "sphere";
            if (primRaw.StartsWith("mesh:"))
            {
                string relm = assets.ResolveMeshRef(primRaw, effectId + "/" + eid, d => Degrade(eid, d));
                primRaw = relm != null ? "fbx:" + relm : "sphere";
            }
            string prim = primRaw.StartsWith("fbx:") ? primRaw : (PRIMITIVE_ALIAS.TryGetValue(primRaw, out var al) ? al : null);
            if (prim == null) { Degrade(eid, $"基元 {primRaw} 没有别名映射,退成 sphere"); prim = "sphere"; }
            var mesh = ResolveMesh(prim, cpar, eid);
            string master = PickMaster(app, "mesh");
            var p = TechniqueParams(carrier, env, motionList, primRaw, out var st, out var lut, out var unm);
            if (prim == "cylinder" || prim == "cone" || prim == "funnel") { p.CapKill = 1.0; p.P[3][0] = 0.0; }
            foreach (var u in unm) Degrade(eid, $"appearance.technique {u} 未映射到 M_VFX_Tree");
            var mic = MakeMic(master, "MIC_" + eid, p, st, lut);
            var rot = new Rot(Py.F(cpar, "roll_deg", 0.0), Py.F(cpar, "pitch_deg", 0.0), Py.F(cpar, "yaw_deg", 0.0));
            bool upright = Py.Truthy(Py.Get(cpar, "upright")) || Py.S(ResolveOrientation(cpar, eid), "forward") == "camera" ||
                           (prim == "plane" && !FLAT_PRIMS.Contains(primRaw) && loc.z > 40.0);
            if (prim == "plane" && upright) mesh = Proc(UeGeometry.FacingQuad("quad_yz_v2"));
            RecordInstances(eid, new List<double[]> { pos });
            double s = prim == "arc" ? scale * 2.0 : scale * WORLD_SCALE_CM / 50.0;
            if (prim.StartsWith("fbx:")) s = scale * WORLD_SCALE_CM / (2.0 * MeshFrame(mesh.exported).halfLen);
            ActorSpec actor;
            if ((prim == "cylinder" || prim == "cone" || prim == "funnel") && Py.Get(cpar, "height") != null)
            {
                double hgt = Py.F(cpar, "height", scale * 4.0);
                actor = Mesh("mesh_" + eid, mesh, mic, loc, rot, 1.0);
                actor.scale = new V3(scale * 2.0, scale * 2.0, hgt);
            }
            else
            {
                actor = Mesh("mesh_" + eid, mesh, mic, loc, rot, s);
                var sxyz = Py.Vec(Py.Get(cpar, "scale_xyz"));
                if (EXEC_V2 && sxyz != null && Py.L(Py.Get(cpar, "scale_xyz")).Count == 3)
                    actor.scale = new V3(actor.scale.x * sxyz[2], actor.scale.y * sxyz[0], actor.scale.z * sxyz[1]);
            }
            actor.castShadow = master == "opaque";
            record["made"] = "mesh+MIC"; record["primitive"] = primRaw; record["master"] = master;
            var rate0 = Py.D(Py.L(Py.Get(sp, "rates")).FirstOrDefault());
            if (Py.S(rate0, "technique") == "periodic_burst")
            {
                string stRes = assets.ResolveTextureRef(st, tag + "/MIC_" + eid, null);
                double period = 1.0 / Math.Max(Py.F(rate0, "per_second", 1.0), 1e-3);
                int reps = Py.Has(rate0, "count") ? Py.I(rate0, "count", 1) : Math.Max(1, (int)(3.0 / Math.Max(period, 0.1)));
                double lifeP = Py.Has(rate0, "lifetime") ? Py.F(rate0, "lifetime", period) : period;
                double st0 = Py.F(env, "start", 0.0);
                var item = new Item { actor = actor, windows = new List<double[]> { new[] { st0, st0 + lifeP } } };
                for (int k = 1; k < reps; k++)
                {
                    var pk = p.Clone();
                    pk.P[4][0] = st0 + k * period; pk.P[4][1] = lifeP; pk.P[5][0] = lifeP;
                    var mk = MakeMic(master, $"MIC_{eid}_{k:00}", pk, stRes, lut);
                    var ak = Mesh($"mesh_{eid}_{k:00}", mesh, mk, loc, rot, 1.0);
                    ak.scale = actor.scale;
                    item.extras.Add(ak);
                    item.windows.Add(new[] { st0 + k * period, st0 + k * period + lifeP });
                }
                var pk0 = p.Clone(); pk0.P[4][1] = lifeP; pk0.P[5][0] = lifeP;
                actor.mat = MakeMic(master, $"MIC_{eid}_00", pk0, stRes, lut);
                var motsK = new List<List<object>>();
                for (int k = 0; k < reps; k++)
                {
                    var mm = new List<object>();
                    foreach (var mo in motionList)
                    {
                        var m2 = Py.Clone(Py.D(mo));
                        m2["params"] = Py.D(m2.ContainsKey("params") ? m2["params"] : null);
                        var mp = Py.D(m2["params"]);
                        if (Py.S(m2, "technique") == "transform_curve" && Py.Truthy(Py.Get(mp, "grow")))
                        {
                            var g = Py.Clone(Py.D(Py.Get(mp, "grow")));
                            g["delay"] = st0 + k * period;
                            mp["grow"] = g;
                        }
                        mm.Add(m2);
                    }
                    motsK.Add(mm);
                }
                item.motion = motsK[0];
                item.extraMotion = motsK.Skip(1).ToList();
                record["made"] = $"mesh+MIC periodic x{reps}";
                return item;
            }
            var revModes = motionList.Select(Py.D).Where(m => Py.S(m, "technique") == "reveal_progress")
                .Select(m => Py.S(Py.D(Py.Get(m, "params")), "mode")).ToList();
            double st1 = Py.F(env, "start", 0.0);
            if (st1 > 0.0 && revModes.Any(md => new[] { "dissolve", "disappear", "vanish", "burst", "decay", "fade" }.Contains(md)))
            {
                double tot = EnvTotal(env);
                return new Item { actor = actor, motion = motionList,
                    windows = new List<double[]> { new[] { st1, st1 + (tot > 0 ? tot : 9.0) + 0.1 } } };
            }
            return new Item { actor = actor, motion = motionList };
        }

        // ------------------------------------------------------------------ 6b FLUID_BANK material instance
        /// <summary>FLUID_BANK / FLUID_STYLE: one MIC per element over MI_Fluid_&lt;vid&gt; — style (texture of the
        /// surface) from data/kb/fluid_styles.json, colours / brightness / start from the tree, flow from the bank variant.</summary>
        void FluidParams(MatSpec m, string vid, Dictionary<string, object> element, Dictionary<string, object> carrier,
            List<object> motionList, Dictionary<string, object> record)
        {
            string eid = Py.S(element, "id");
            var ap = Py.D(Py.Get(Py.D(Py.Get(carrier, "appearance")), "params"));
            var env0 = Py.D(Py.Get(Py.D(Py.Get(element, "phase")), "envelope"));
            var styles = assets.FluidStyles;
            string sn = Py.S(ap, "style") ?? "lava_river";
            if (sn.StartsWith("_") || !Py.Has(styles, sn)) { Degrade(eid, $"流体风格 {sn} 不在 data/kb/fluid_styles.json,退回 lava_river"); sn = "lava_river"; }
            var st = Py.D(Py.Get(styles, sn)); var sc = Py.D(Py.Get(st, "colors"));
            double speed = 1.0;
            foreach (var mo in motionList)
                if (Py.S(Py.D(mo), "technique") == "vat_baked") { speed = Py.F(Py.D(Py.Get(Py.D(mo), "params")), "speed", 1.0); break; }
            var meta = assets.FluidMeta(vid);
            if (meta == null) { Degrade(eid, $"流体库变体 {vid} 不在 data/tex3b/vat/fluid_bank"); return; }
            var tile = Py.Vec(Py.Get(meta, "tile_px")) ?? new[] { 66.0, 130.0 };
            // material-instance values are float32 in UE
            double F32(double x) => (float)x;
            double durMi = F32(Py.F(meta, "duration_s", 3.2)), frames = F32(Py.F(meta, "frames", 64));
            double[] Lin(string hx) { var c = HexRgb(hx); return new[] { Math.Pow(c[0] / 255.0, 2.2), Math.Pow(c[1] / 255.0, 2.2), Math.Pow(c[2] / 255.0, 2.2) }; }
            m.vec["ST0"] = new[] { Py.F(st, "id", 1), 0.6, 0.0 };
            m.vec["ST1"] = new[] { Py.F(st, "rough", 0.75), Py.F(st, "metal", 0.0), Py.F(st, "spec", 0.3) };
            m.vec["ST2"] = new[] { 0.008, 1.4, Py.F(st, "relief", 2.5) };
            m.vec["MainColor"] = Lin(Py.S(ap, "color") ?? Py.S(sc, "main"));
            m.vec["HotColor"] = Lin(Py.S(ap, "color_to") ?? Py.S(sc, "hot"));
            m.vec["DeepColor"] = Lin(Py.S(sc, "deep"));
            m.vec["CrustColor"] = Lin(Py.S(ap, "crust") ?? Py.S(sc, "crust"));
            m.vec["P0"] = new[] { Py.F(env0, "start", 0.0), durMi / Math.Max(speed, 0.05), frames };
            m.vec["P1"] = new[] { F32(Py.F(meta, "tiles", 8)), F32(Py.F(meta, "h_max_cm", 30)), F32(Py.F(meta, "v_max_cm_s", 100)) };
            m.vec["P2"] = new[] { F32(tile[0]), F32(tile[1]), 6.0 * Py.F(ap, "intensity", 1.0) };
            m.texA = Path.Combine(assets.FluidBankDir, vid, "field.png");
            m.texB = Path.Combine(assets.repoRoot, "data", "tex3b", "vat", "lava_cracks.png");
            m.name = "MIC_" + eid;
            record["fluid_style"] = sn;
        }

        // ------------------------------------------------------------------ 12
        Item PlaceCards(Dictionary<string, object> element, Dictionary<string, object> carrier, Dictionary<string, object> cpar,
            Dictionary<string, object> app, Dictionary<string, object> env, Dictionary<string, object> sp,
            Dictionary<string, object> tparams, string topoT, Dictionary<string, Dictionary<string, object>> motions,
            Dictionary<string, object> record)
        {
            string eid = Py.S(element, "id");
            var rate = Py.D(Py.L(Py.Get(sp, "rates")).FirstOrDefault());
            int count = Py.S(rate, "technique") == "constant"
                ? (int)(Py.F(rate, "per_second", 30) * Py.F(rate, "lifetime", 1.0))
                : Py.I(rate, "count", 40);
            count = Math.Max(AGENT_EXT ? 1 : 4, Math.Min(count, 4000));   // extended: as many cards as the tree says
            double radiusM = Py.F(tparams, "radius", 0.3);
            var center = Py.Vec(Py.Or(Py.Get(tparams, "center"), Py.Get(tparams, "position"), null)) ?? new[] { 0.0, 1.0, 0.0 };
            var rnd = new PyRandom(5);
            var pts = new List<V3>();
            var ptsM = new List<double[]>();
            string lookPre = CardLook(Py.L(Py.Get(app, "techniques")).Select(Py.D).Where(t => Py.S(t, "technique") == "noise_mask")
                .Select(t => Py.S(Py.D(Py.Get(t, "params")), "texture")).FirstOrDefault());   // PARTICLE_SYSTEM
            var par = RelationPoints(element, count);
            var ccm = CUSTOM_MATERIAL ? CustomSpecOf(element) : null;      // CUSTOM_CARD
            if (NIAGARA_CARRIER && lookPre != null && NIAGARA_SYS.ContainsKey(lookPre) && ccm != null)
                record["niagara_skip"] = "custom_material: drawn as cards with the custom material, no Niagara template";
            else if (NIAGARA_CARRIER && lookPre != null && NIAGARA_SYS.ContainsKey(lookPre) && AGENT_EXT && !Py.Truthy(Py.Get(cpar, "niagara")))
                record["niagara_skip"] = "no template unless carrier.params.niagara asks for it (as the UE extended preset)";
            else if (NIAGARA_CARRIER && lookPre != null && NIAGARA_SYS.ContainsKey(lookPre))
            {
                // NIAGARA_CARRIER: same choice as UE; the template system itself is UE-only (Unity keeps the cards)
                motions.TryGetValue("velocity_direction", out var vdN);
                double upN = Py.F(vdN, "up", 0.0), sz0 = Py.F(cpar, "size", 0.3);
                bool compact = ((topoT == "cone" || topoT == "cylinder" || topoT == "single_placement") && radiusM <= 0.5)
                               || ((topoT == "sphere" || topoT == "hemisphere") && 2.0 * radiusM <= 1.5 * sz0);
                var shaped = motions.Keys.Where(NIAGARA_SHAPED_MOTION.Contains).OrderBy(x => x, StringComparer.Ordinal).ToList();
                bool free = (lookPre == "explosion" && Py.F(vdN, "radial", 0.0) > 0.0) || ((lookPre == "fire" || lookPre == "smoke") && upN > 0.2);
                bool shapeOk = NIAGARA_SHAPE && (lookPre == "fire" || lookPre == "smoke") && NIAGARA_SHAPE_TOPOS.Contains(topoT ?? "");
                bool lava = lookPre == "fire" && System.Text.RegularExpressions.Regex.IsMatch((eid ?? "").ToLowerInvariant(), "lava|magma|molten|erupt|volcan");
                string skip = lava ? "岩浆 / 喷发不是火焰,保留原卡片" : par != null ? "长在父部件上"
                    : !(compact || shapeOk) ? $"出生形状 {topoT}(半径 {radiusM:F2} m)是造型,模板接不了"
                    : shaped.Count > 0 ? "有造型运动" : !free ? "原地不动(不上升 / 不迸开)" : null;
                if (skip != null) record["niagara_skip"] = skip;
                else
                {
                    record["niagara_ue"] = NIAGARA_SYS[lookPre];
                    result.unityNotes.Add($"{eid}: UE 用 Niagara 模板 {NIAGARA_SYS[lookPre]}(引擎实时粒子模拟),Unity 没有对应系统,按卡片粒子近似");
                }
            }
            if (par != null)
            {
                foreach (var q0 in par)
                {
                    var q = new[] { q0[0] + (rnd.Random() - 0.5) * 0.04, q0[1] + (rnd.Random() - 0.5) * 0.04, q0[2] + (rnd.Random() - 0.5) * 0.04 };
                    ptsM.Add(q); pts.Add(UeMath.UnityToUe(q));
                }
            }
            for (int k = 0; k < (par == null ? count : 0); k++)
            {
                double u = rnd.Random(), v = rnd.Random();
                double px, py, pz;
                if (topoT == "sphere" || topoT == "hemisphere")
                {
                    double th = 2 * Math.PI * u, ph = Math.Acos(2 * v - 1);
                    double rr = Py.Truthy(Py.Get(tparams, "shell")) ? radiusM : radiusM * Math.Pow(rnd.Random(), 1.0 / 3.0);
                    px = center[0] + rr * Math.Sin(ph) * Math.Cos(th);
                    py = topoT == "hemisphere" ? center[1] + Math.Abs(rr * Math.Cos(ph)) : center[1] + rr * Math.Cos(ph);
                    pz = center[2] + rr * Math.Sin(ph) * Math.Sin(th);
                }
                else if (topoT == "arc_circle" || topoT == "cylinder" || topoT == "cone")
                {
                    // PARTICLE_SYSTEM: smoke / fire cones and columns spawn in a solid disc (rings stay rings)
                    double a = 2 * Math.PI * u, rr = lookPre != null && topoT != "arc_circle" ? radiusM * Math.Sqrt(v) : radiusM * (0.85 + 0.3 * v);
                    px = center[0] + rr * Math.Cos(a);
                    py = center[1] + (v - 0.5) * Py.F(tparams, "height", 0.1);
                    pz = center[2] + rr * Math.Sin(a);
                }
                else if (topoT == "box")
                {
                    var size = Py.Vec(Py.Get(tparams, "size")) ?? new[] { 2.0, 0.2, 2.0 };
                    px = center[0] + (u - 0.5) * size[0];
                    py = center[1] + (v - 0.5) * size[1];
                    pz = center[2] + (rnd.Random() - 0.5) * size[2];
                }
                else if (EXEC_V2 && TOPO_EXTRA.Contains(topoT))
                {
                    var (p3, _) = SampleTopologyPoint(topoT, tparams, center, rnd, k, count);
                    px = p3[0]; py = p3[1]; pz = p3[2];
                }
                else
                {
                    px = center[0] + (u - 0.5) * 0.06; py = center[1] + (v - 0.5) * 0.06; pz = center[2] + (rnd.Random() - 0.5) * 0.06;
                }
                ptsM.Add(new[] { px, py, pz }); pts.Add(UeMath.UnityToUe(px, py, pz));
            }
            RecordInstances(eid, ptsM);
            double zmin = pts.Min(p => p.z), zr = Math.Max(pts.Max(p => p.z) - zmin, 1.0);
            if (CARD_LOWEST) zmin -= 1.0;
            ColorPair(app, out var col, out var colTo);
            string blend = Py.S(app, "blend");
            bool alphaCard = CARD_V2 && (blend == "alpha" || blend == "alpha_composite" || blend == "masked" || blend == "opaque");
            LutSpec lut;
            if (col != null)
            {
                int[] c0 = HexRgb(col), c1 = HexRgb(colTo ?? col);
                lut = alphaCard
                    ? new LutSpec { c0 = c1, c1 = c0, cMid = new[] { (c0[0] + c1[0]) / 2, (c0[1] + c1[1]) / 2, (c0[2] + c1[2]) / 2 } }
                    : new LutSpec { c0 = c1, c1 = new[] { (int)(c0[0] * 0.25), (int)(c0[1] * 0.25), (int)(c0[2] * 0.25) }, cMid = c0 };
            }
            else lut = new LutSpec { file = "lut_fire.png" };
            double start = Py.F(env, "start", 0.0);
            double lifetime = Py.F(rate, "lifetime", 1.2);
            motions.TryGetValue("velocity_direction", out var vd);
            double up = Py.F(vd, "up", 0.0), down = Py.F(vd, "down", 0.0);
            double riseCm = (up - down) * 100.0;
            var (v2, v2used) = CardV2Params(element, Py.Vec(Py.Get(tparams, "center")) ?? new[] { 0.0, 1.0, 0.0 });
            if (motions.ContainsKey("velocity_direction") && up == 0.0 && down == 0.0 && !v2used.Contains("velocity_direction")) riseCm = 45.0;
            if (motions.TryGetValue("force", out var fo) && riseCm == 0.0 && !v2used.Contains("force")) riseCm = -Py.F(fo, "gravity", -0.3) * 60.0;
            if ((v2used.Contains("velocity_direction") || v2used.Contains("force") || Py.Truthy(Py.Get(element, "_orbit_trail"))) && riseCm == 0.0)
                riseCm = 0.002;
            double wander = Py.F(motions.TryGetValue("turbulence", out var tu) ? tu : null, "strength", 0.0) * 60.0;
            double sizeCm = Py.F(cpar, "size", 0.05) * 100.0;
            double intensity = Py.F(Py.D(Py.Get(app, "params")), "intensity", 1.0) * 3.0;
            double spread = Py.F(env, "appearance", 0.3);
            string cardTex = null; var p8 = new[] { 0.0, 0.0, 0.0 }; double? fbFps = null;
            foreach (var to in Py.L(Py.Get(app, "techniques")))
            {
                var t = Py.D(to); var tp = Py.D(Py.Get(t, "params"));
                if (Py.S(t, "technique") == "noise_mask" && Py.Truthy(Py.Get(tp, "texture"))) cardTex = Py.S(tp, "texture");
                else if (Py.S(t, "technique") == "flipbook")
                {
                    var lay = (Py.S(tp, "layout", "8x8") ?? "8x8").ToLowerInvariant().Split('x');
                    if (lay.Length == 2 && int.TryParse(lay[0], out var lc) && int.TryParse(lay[1], out var lr)) { p8[0] = lc; p8[1] = lr; }
                    fbFps = Py.F(tp, "fps", 12.0);
                }
            }
            if (cardTex != null && cardTex.StartsWith("flip:"))
            {
                var g = assets.FlipGrid(cardTex);
                if (g != null)
                {
                    p8[0] = Py.F(g, "cols", 1); p8[1] = Py.F(g, "rows", 1);
                    double fps = fbFps ?? Py.F(g, "fps_default", 12);
                    p8[2] = Py.Truthy(Py.Get(g, "oneshot")) ? -Math.Abs(fps) : Math.Abs(fps);
                }
            }
            else if (fbFps != null && p8[0] > 0) p8[2] = fbFps.Value;
            string look = CardLook(cardTex);                                    // PARTICLE_LOOK
            if (look != null && riseCm == 0.0 && p8[2] >= 0.0) riseCm = 0.002;  // still smoke / fire also runs the life cycle
            double cardInt = alphaCard ? intensity * ALPHA_CARD_LIFT : intensity;
            bool rising = riseCm != 0 || motions.ContainsKey("velocity_direction") || motions.ContainsKey("force");
            // AGENT_EXT (tree_compile_agent.py, card branch): the extended card parameters come with the tree
            // (element._ext.card, written by godot_exec/ext.py from agent_ext.card_ax_vecs). gather_scatter sets the
            // gathering; without it a card is born in place instead of flying in from the world origin for 0.3 s.
            var p4 = new[] { start, 0.3, spread }; double scatter = 0.0; var gatherFrom = new V3(0, 0, 0);
            if (AGENT_EXT)
            {
                var xc = Py.D(Py.Get(Py.D(Py.Get(element, "_ext")), "card"));
                v2 = v2 == null ? new Dictionary<string, double[]>() : new Dictionary<string, double[]>(v2);
                foreach (var kv in Py.D(Py.Get(xc, "vecs")))
                    if (Py.Vec(kv.Value) is double[] xv && xv.Length >= 3) v2[kv.Key] = xv;
                var gath = Py.L(Py.Get(xc, "gather"));
                if (gath.Count >= 4 && Py.Vec(gath[1]) is double[] gc && gc.Length == 3)
                {
                    double gDur = Convert.ToDouble(gath[2], CultureInfo.InvariantCulture), gDelay = Convert.ToDouble(gath[3], CultureInfo.InvariantCulture);
                    p4 = new[] { start + gDelay, Math.Max(gDur, 0.05), spread };
                    scatter = Convert.ToDouble(gath[0], CultureInfo.InvariantCulture);
                    gatherFrom = UeMath.UnityToUe(gc);
                }
                else
                {
                    p4 = new[] { start, 0.001, spread };
                    gatherFrom = UeMath.UnityToUe(center);
                    record["card_origin"] = "born in place";
                }
                var xused = Py.L(Py.Get(xc, "used")).Select(x => Convert.ToString(x, CultureInfo.InvariantCulture)).ToList();
                if (motions.ContainsKey("tumble")) xused.Add("tumble");
                if (Py.L(Py.Get(app, "techniques")).Select(Py.D).Any(t => Py.S(t, "technique") == "iridescent"))
                {
                    string irid = Py.S(Py.D(Py.Get(element, "_ext")), "irid_lut");
                    if (irid != null && File.Exists(irid)) { lut = new LutSpec { file = irid }; xused.Add("iridescent"); }   // the rainbow band runs over the card's life
                }
                if (xused.Count > 0) { xused.Sort(StringComparer.Ordinal); record["card_ext"] = xused; }
            }
            MatSpec CardMic(string master, double inten, string texRef) =>
                MakePointsMic(master, "MIC_" + eid, lut, p4, scatter,
                    new[] { sizeCm, wander * 0.4, 1.0 }, new[] { 0.0, zmin, zr }, gatherFrom, inten,
                    new[] { rising ? riseCm : 0.0, lifetime, wander }, texRef, p8, v2 == null ? null : new Dictionary<string, double[]>(v2),
                    look, look != null && par == null && Math.Abs(riseCm) > 1.0 ? SpawnJitter(topoT, tparams) : null,
                    Math.Abs(riseCm) > 1.0 || v2used.Contains("velocity_direction") || v2used.Contains("force"));
            var mat = CardMic(alphaCard ? "alpha" : "additive", cardInt, cardTex);
            if (ccm != null)
            {
                // CUSTOM_CARD: the card master with its output replaced. Brightness comes from emissive_intensity
                // (card intensity 1, no x3 / alpha lift); the mask is the card shape when the card has no texture.
                string maskRef = Py.Truthy(Py.Get(ccm, "mask")) ? Convert.ToString(Py.Get(ccm, "mask"), System.Globalization.CultureInfo.InvariantCulture) : null;
                if (maskRef != null && cardTex != null)
                    Degrade(eid, "the card already has a noise_mask texture: custom_material.mask is not added on top (the shape is the noise_mask texture)");
                try
                {
                    var cmat = CardMic(Py.S(ccm, "blend", "additive") == "additive" ? "additive" : "alpha", 1.0, cardTex ?? maskRef);
                    CustomCardMat(cmat, eid, ccm);
                    cmat.name = "MIC_" + eid + "_cm";
                    cmat.fallback = mat;
                    mat = cmat;
                    record["custom_material"] = $"card custom material ({cmat.master}){(Py.Truthy(Py.Get(ccm, "hlsl")) ? " +hlsl" : "")}";
                    result.customMaterials.Add(eid);
                }
                catch (CustomFailed ex)
                {
                    Degrade(eid, $"{ex.Message}; the element keeps its default material");
                    record["custom_material"] = "not built";
                }
            }
            if (look != null) record["particle_look"] = look;
            record["made"] = $"cards x{pts.Count}"; record["rise_cm_s"] = riseCm;
            return new Item { actor = Mesh("cards_" + eid, Proc(UeGeometry.PointCloud("cards_" + eid, pts)), mat, new V3(0, 0, 0), Rot.Zero, 1.0) };
        }

        // ------------------------------------------------------------------ 14
        Item PlaceRingStack(Dictionary<string, object> element, Dictionary<string, object> carrier, Dictionary<string, object> cpar,
            Dictionary<string, object> app, Dictionary<string, object> env, Dictionary<string, object> tparams,
            List<object> motionList, Dictionary<string, object> record)
        {
            string eid = Py.S(element, "id");
            int nRing = Math.Max(1, Py.I(tparams, "rings", 24));
            double height = Py.F(tparams, "height", 3.8), rB = Py.F(tparams, "radius_bottom", 0.25), rT = Py.F(tparams, "radius_top", 1.8);
            double ppow = Py.F(tparams, "profile_pow", 1.4);
            var center = Py.Vec(Py.Get(tparams, "center")) ?? new[] { 0.0, 0.0, 0.0 };
            double overlap = Py.F(tparams, "overlap", 1.4), tilt = Py.F(tparams, "tilt_deg", 5.0);
            double spinJit = Py.F(tparams, "spin_jitter", 0.35), tileJit = Py.F(tparams, "tile_jitter", 0.5);
            object eroTop = Py.Get(tparams, "erosion_top");
            var rnd = new PyRandom(Py.I(tparams, "seed", 11));
            string master = PickMaster(app, "mesh");
            var p = TechniqueParams(carrier, env, motionList, "funnel", out var st, out var lut, out var unm);
            foreach (var u in unm) Degrade(eid, $"appearance.technique {u} 未映射到 M_VFX_Tree");
            p.P[3][0] = 0.0; p.CapKill = 0.0;
            if (Py.Get(cpar, "bands") != null) p.P[1][0] = Py.F(cpar, "bands", 0);
            var mesh = Proc(UeGeometry.Torus("torus_ring_v1"));
            double baseTile = p.P[2][1], baseEro = p.P[1][1];
            double baseSpin = 0.0;
            foreach (var mo in motionList)
                if (Py.S(Py.D(mo), "technique") == "transform_curve") baseSpin = Py.F(Py.D(Py.Get(Py.D(mo), "params")), "spin", 0.0);
            var item = new Item();
            var motions = new List<List<object>>();
            double stepM = height / Math.Max(nRing - 1, 1);
            for (int i = 0; i < nRing; i++)
            {
                double h = i / (double)Math.Max(nRing - 1, 1);
                double rM = rB + (rT - rB) * Math.Pow(h, ppow);
                var pr = p.Clone();
                pr.P[2][1] = baseTile * (1.0 + tileJit * (2.0 * rnd.Random() - 1.0));
                pr.P[2][2] = p.P[2][2] + 0.06 * rnd.Random();
                if (eroTop != null) pr.P[1][1] = baseEro + (Py.F(eroTop) - baseEro) * h;
                pr.P[1][1] = Math.Max(0.0, Math.Min(0.95, pr.P[1][1] + 0.04 * (2.0 * rnd.Random() - 1.0)));
                var mic = MakeMic(master, $"MIC_{eid}_{i:00}", pr, st, lut);
                V3 li = UeMath.UnityToUe(center[0], center[1] + h * height, center[2]);
                double rr = tilt * (2.0 * rnd.Random() - 1.0), rp = tilt * (2.0 * rnd.Random() - 1.0), ry = 360.0 * rnd.Random();
                var a = Mesh($"ring_{eid}_{i:00}", mesh, mic, li, new Rot(rr, rp, ry), 1.0);
                double sxy = rM * 100.0 / 50.0;
                double sz = nRing > 1 ? overlap * stepM * 100.0 / 24.0 : sxy * 0.3;
                a.scale = new V3(sxy, sxy, sz);
                if (item.actor == null) item.actor = a; else item.extras.Add(a);
                var mm = new List<object>();
                foreach (var mo in motionList)
                {
                    var m2 = Py.Clone(Py.D(mo));
                    if (!(m2.ContainsKey("params") && m2["params"] is Dictionary<string, object>)) m2["params"] = new Dictionary<string, object>();
                    if (Py.S(m2, "technique") == "transform_curve")
                        Py.D(m2["params"])["spin"] = baseSpin * (1.0 + spinJit * (2.0 * rnd.Random() - 1.0));
                    mm.Add(m2);
                }
                motions.Add(mm);
            }
            item.motion = motions[0];
            item.extraMotion = motions.Skip(1).ToList();
            record["made"] = $"ring-stack x{nRing}";
            return item;
        }

        // ------------------------------------------------------------------ 15
        Item PlaceMeshParticles(Dictionary<string, object> element, Dictionary<string, object> carrier, Dictionary<string, object> cparIn,
            Dictionary<string, object> app, Dictionary<string, object> env, Dictionary<string, object> sp,
            Dictionary<string, object> tparams, string topoT, List<object> motionList,
            Dictionary<string, Dictionary<string, object>> mots, Dictionary<string, object> record)
        {
            string eid = Py.S(element, "id");
            var rate = Py.D(Py.L(Py.Get(sp, "rates")).FirstOrDefault());
            int count = Py.I(rate, "count", 24);
            if (count > 600) { Degrade(eid, $"spawn.rates count {count} 超出网格粒子上限,近似为 600"); count = 600; }
            double rad = Py.F(tparams, "radius", 0.4);
            var center = Py.Vec(Py.Get(tparams, "center")) ?? new[] { 0.0, 1.0, 0.0 };
            var cpMp = FacingToOrientation(carrier, cparIn, eid);
            double dropScale = Py.F(cpMp, "scale", 0.05);
            var rnd = new PyRandom(Py.I(tparams, "seed", 23));
            string master = PickMaster(app, "mesh");
            var p = TechniqueParams(carrier, env, motionList, "sphere", out var st, out var lut, out var unm);
            foreach (var u in unm) Degrade(eid, $"appearance.technique {u} 未映射到 M_VFX_Tree");
            p.P[3][0] = 0.0;
            string praw = Py.S(cpMp, "primitive", "sphere") ?? "sphere";
            if (praw.StartsWith("mesh:"))
            {
                string relm = assets.ResolveMeshRef(praw, effectId + "/" + eid, d => Degrade(eid, d));
                praw = relm != null ? "fbx:" + relm : "sphere";
                cpMp = Py.Clone(cpMp); cpMp["primitive"] = praw;
            }
            bool isFbx = praw.StartsWith("fbx:");
            string primMp = isFbx ? praw : (PRIMITIVE_ALIAS.TryGetValue(praw, out var al) ? al : "sphere");
            var ORI = ResolveOrientation(cpMp, eid);
            if (primMp == "plane" && Py.S(ORI, "forward") == "camera") primMp = "facing_quad";
            if (primMp != "facing_quad" && !isFbx && p.TexColor == 0) p.FresnelGain = Math.Max(p.FresnelGain, 0.8);
            MeshSpec mesh = primMp != "sphere" ? ResolveMesh(primMp, cpMp, eid) : Exported("Sphere");
            var scaleXyz = Py.Vec(Py.Get(cpMp, "scale_xyz"));
            (Rot pre, double halfLen, double baseGap)? mf = isFbx ? MeshFrame(mesh.exported) : ((Rot, double, double)?)null;
            ORI = ResolveOrientation(cpMp, eid);
            string orientUp = Py.S(ORI, "up"), pivot = Py.S(ORI, "pivot");
            double yawRand = Py.F(ORI["yaw_jitter_deg"]), rollRand = Py.F(ORI["roll_jitter_deg"]);
            string fwd = Py.S(ORI, "forward");
            bool upright = fwd == "camera", orientOut = fwd == "outward", orientIn = fwd == "inward", orientPath = fwd == "path" || fwd == "velocity";
            double stagger = Py.F(cpMp, "stagger", 0.0), life = Py.F(cpMp, "life", 0.0), start0 = Py.F(env, "start", 0.0);
            var pts = new List<(double[] p, double[] d)>();
            var par = RelationPoints(element, count);
            if (par != null)
                foreach (var q in par) pts.Add((q, new[] { q[0] - center[0], q[1] - center[1], q[2] - center[2] }));
            else if (topoT == "sequential")
            {
                var cpsL = Py.L(Py.Get(tparams, "control_points"));
                var cps = cpsL.Count > 0 ? cpsL.Select(c => Py.Vec(c)).ToList()
                    : new List<double[]> { new[] { -1.0, 1.0, 0.0 }, new[] { -0.3, 1.4, 0.3 }, new[] { 0.3, 1.4, -0.3 }, new[] { 1.0, 1.0, 0.0 } };
                for (int k = 0; k < count; k++)
                {
                    double t = k / (double)Math.Max(count - 1, 1);
                    if (PolyPoint(tparams, t, out var sp0, out var sd0)) { pts.Add((sp0, sd0)); continue; }
                    var pp = UeGeometry.CubicBezierM(cps[0], cps[1], cps[2], cps[3], t);
                    var p2 = UeGeometry.CubicBezierM(cps[0], cps[1], cps[2], cps[3], Math.Min(1.0, t + 0.01));
                    pts.Add((pp, new[] { p2[0] - pp[0], p2[1] - pp[1], p2[2] - pp[2] }));
                }
            }
            else
            {
                for (int k = 0; k < count; k++)
                {
                    double u = rnd.Random(), v = rnd.Random();
                    double px, py, pz; double[] d;
                    if (topoT == "sphere" || topoT == "hemisphere")
                    {
                        double th = 2 * Math.PI * u, ph = Math.Acos(2 * v - 1), rr = rad * (0.9 + 0.5 * rnd.Random());
                        px = center[0] + rr * Math.Sin(ph) * Math.Cos(th);
                        py = center[1] + rr * Math.Cos(ph) * (topoT == "hemisphere" ? 0.6 : 1.0);
                        pz = center[2] + rr * Math.Sin(ph) * Math.Sin(th);
                        if (topoT == "hemisphere") py = center[1] + Math.Abs(py - center[1]);
                        d = new[] { px - center[0], py - center[1], pz - center[2] };
                    }
                    else if (topoT == "arc_circle")
                    {
                        double th = 2 * Math.PI * u, rr = rad * (0.9 + 0.5 * rnd.Random());
                        px = center[0] + rr * Math.Cos(th); py = center[1]; pz = center[2] + rr * Math.Sin(th);
                        d = new[] { Math.Cos(th), 0.0, Math.Sin(th) };
                        if (Py.S(tparams, "plane", "xz") == "xy")
                        {
                            px = center[0] + rr * Math.Cos(th); py = center[1] + rr * Math.Sin(th); pz = center[2];
                            d = new[] { Math.Cos(th), Math.Sin(th), 0.0 };
                        }
                    }
                    else if (topoT == "cone")
                    {
                        double hgt = Py.Has(tparams, "height") ? Py.F(tparams, "height", rad) : rad;
                        double th = 2 * Math.PI * u, tt = 0.35 + 0.65 * v, rr = rad * tt;
                        px = center[0] + rr * Math.Cos(th); py = center[1] + hgt * tt; pz = center[2] + rr * Math.Sin(th);
                        d = new[] { rr * Math.Cos(th), hgt * tt, rr * Math.Sin(th) };
                    }
                    else if (topoT == "torus")
                    {
                        double tube = Py.Has(tparams, "tube") ? Py.F(tparams, "tube", 0) : rad * 0.15;
                        double th = 2 * Math.PI * u, ph = 2 * Math.PI * v, rr = rad + tube * Math.Cos(ph);
                        px = center[0] + rr * Math.Cos(th); py = center[1] + tube * Math.Sin(ph); pz = center[2] + rr * Math.Sin(th);
                        d = new[] { Math.Cos(th), 0.0, Math.Sin(th) };
                    }
                    else if (EXEC_V2 && topoT == "cylinder")
                    {
                        double th = 2 * Math.PI * u, rr = rad * Math.Sqrt(rnd.Random());
                        px = center[0] + rr * Math.Cos(th); py = center[1] + (v - 0.5) * Py.F(tparams, "height", 0.4); pz = center[2] + rr * Math.Sin(th);
                        d = new[] { Math.Cos(th), 0.0, Math.Sin(th) };
                    }
                    else if (EXEC_V2 && TOPO_EXTRA.Contains(topoT))
                    {
                        var (p3, d3) = SampleTopologyPoint(topoT, tparams, center, rnd, k, count);
                        px = p3[0]; py = p3[1]; pz = p3[2]; d = d3;
                    }
                    else
                    {
                        var size = Py.Vec(Py.Get(tparams, "size")) ?? new[] { 2.0, 1.0, 2.0 };
                        px = center[0] + (u - 0.5) * size[0]; py = center[1] + (v - 0.5) * size[1]; pz = center[2] + (rnd.Random() - 0.5) * size[2];
                        d = null;
                    }
                    pts.Add((new[] { px, py, pz }, d));
                }
            }
            var mics = new List<MatSpec>();
            if (stagger > 0.0)
            {
                double totLife = life > 0 ? life : Math.Max(0.5, Py.F(env, "appearance", 0.3) + Py.F(env, "climax", 0.3)
                                                                + Py.F(env, "sustain", 1.0) + Py.F(env, "dissipation", 0.3));
                for (int k = 0; k < count; k++)
                {
                    var pk = p.Clone();
                    pk.P[4][0] = start0 + k * stagger; pk.P[4][1] = totLife; pk.P[5][0] = totLife;
                    mics.Add(MakeMic(master, $"MIC_{eid}_{k:00}", pk, st, lut));
                }
            }
            else
            {
                var m0 = MakeMic(master, "MIC_" + eid, p, st, lut);
                for (int k = 0; k < count; k++) mics.Add(m0);
            }
            var item = new Item();
            var windows = new List<double[]>();
            RecordInstances(eid, pts.Select(x => x.p));
            for (int k = 0; k < pts.Count; k++)
            {
                var (pp, d) = pts[k];
                V3 lk = UeMath.UnityToUe(pp);
                Rot rk;
                if (upright)
                {
                    double rr = rollRand * (rnd.Random() - 0.5), yy = yawRand * (rnd.Random() - 0.5);
                    rk = new Rot(rr, 0.0, yy);
                }
                else if ((orientOut || orientIn || orientPath) && d != null)
                {
                    V3 dv = UeMath.UnityToUe(d, 100.0);
                    V3 fw = orientIn ? -dv : dv;
                    rk = orientUp == "world_up" ? UeMath.MakeRotFromZX(fw, new V3(0, 0, 1)) : UeMath.MakeRotFromZ(fw);
                }
                else rk = new Rot(0.0, 0.0, yawRand * rnd.Random());
                if (mf != null) rk = UeMath.Compose(mf.Value.pre, rk);
                if (Py.F(ORI["roll_deg"]) != 0) rk = UeMath.Compose(new Rot(Py.F(ORI["roll_deg"]), 0, 0), rk);
                double jitS = 0.6 + 0.8 * rnd.Random();
                double sc = mf != null ? dropScale * jitS * WORLD_SCALE_CM / mf.Value.halfLen * 0.5 : dropScale * jitS * WORLD_SCALE_CM / 50.0;
                if (pivot == "base" && d != null && !orientIn)
                {
                    double gap = (mf != null ? mf.Value.baseGap : 50.0) * sc;
                    V3 dvn = UeMath.UnityToUe(d, 100.0);
                    double nd = dvn.Length; if (nd == 0) nd = 1.0;
                    lk = lk + dvn / nd * gap;
                }
                var a = Mesh($"mp_{eid}_{k:00}", mesh, mics[k], lk, rk, sc);
                if (scaleXyz != null && mf == null)
                {
                    double jit = 0.8 + 0.4 * rnd.Random();
                    a.scale = new V3(scaleXyz[0] * jit, scaleXyz[1] * jit, scaleXyz[2] * jit);
                }
                if (item.actor == null) item.actor = a; else item.extras.Add(a);
                if (stagger > 0.0)
                {
                    double t0 = start0 + k * stagger;
                    windows.Add(new[] { t0, t0 + (life > 0 ? life : 9.0) });
                }
            }
            if (item.actor == null) { Degrade(eid, "mesh 粒子数量为 0"); return null; }
            record["made"] = $"mesh-particles x{count}";
            var own = motionList.Where(m => new[] { "orbit", "transform_curve", "projectile_arc" }.Contains(Py.S(Py.D(m), "technique"))).ToList();
            mots.TryGetValue("tumble", out var tumble);
            mots.TryGetValue("velocity_direction", out var vel);
            mots.TryGetValue("drag", out var drag);
            var perActor = new List<List<object>>();
            var rnd2 = new PyRandom(29);
            int nAct = 1 + item.extras.Count;
            for (int k = 0; k < nAct; k++)
            {
                var mm = new List<object>();
                Dictionary<string, object> tc = null;
                foreach (var mo in own)
                {
                    var m2 = Py.Clone(Py.D(mo));
                    if (!(m2.ContainsKey("params") && m2["params"] is Dictionary<string, object>)) m2["params"] = new Dictionary<string, object>();
                    var mp = Py.D(m2["params"]);
                    if (Py.S(m2, "technique") == "orbit" && (orientOut || orientIn) && Py.Truthy(ORI["follow"])) mp["face_radial"] = true;
                    if (Py.S(m2, "technique") == "projectile_arc")
                    {
                        double stag = Py.F(mp, "stagger", 0.0);
                        mp["delay"] = Py.F(mp, "delay", 0.0) + stag * rnd2.Random();
                    }
                    if (Py.S(m2, "technique") == "transform_curve") tc = m2;
                    mm.Add(m2);
                }
                if (tumble != null || vel != null)
                {
                    if (tc == null)
                    {
                        tc = new Dictionary<string, object> { ["technique"] = "transform_curve", ["params"] = new Dictionary<string, object>() };
                        mm.Add(tc);
                    }
                    var tcp = Py.D(tc["params"]);
                    if (tumble != null)
                    {
                        double rateT = Py.F(tumble, "rate", 0.6);
                        double r1 = rnd2.Random(), r2 = rnd2.Random();
                        tcp["spin"] = rateT * (0.5 + r1) * (r2 < 0.5 ? 1 : -1);
                        tcp["spin_axis"] = Py.Truthy(Py.Get(tumble, "axis")) ? Py.Get(tumble, "axis") : rnd2.Choice(new[] { "roll", "pitch", "yaw" });
                    }
                    if (vel != null)
                    {
                        double up = Py.F(vel, "up", 0.0), dn = Py.F(vel, "down", 0.0), side = Py.F(vel, "side", 0.0);
                        double jx = side * (2.0 * rnd2.Random() - 1.0);
                        jx += Py.F(vel, "wind", 0.0) * (0.6 + 0.8 * rnd2.Random());
                        double dy = (up - dn) * (0.7 + 0.6 * rnd2.Random());
                        double dz = side * (2.0 * rnd2.Random() - 1.0);
                        var dr = new[] { jx, dy, dz };
                        double radial = Py.F(vel, "radial", 0.0);
                        if (radial != 0.0 && k < pts.Count && pts[k].d != null)
                        {
                            var dvec = pts[k].d; double nrm = Math.Sqrt(dvec.Sum(x => x * x)); if (nrm == 0) nrm = 1.0;
                            double jr = radial * (0.7 + 0.6 * rnd2.Random());
                            for (int i = 0; i < 3; i++) dr[i] += dvec[i] / nrm * jr;
                        }
                        tcp["drift"] = Py.NumList(dr);
                        if (drag != null) tcp["drift_decay"] = Py.F(drag, "strength", 0.8);
                    }
                }
                if (stagger > 0.0 && tc != null && Py.Truthy(Py.Get(Py.D(tc["params"]), "grow")))
                {
                    var g = Py.Clone(Py.D(Py.Get(Py.D(tc["params"]), "grow")));
                    g["delay"] = start0 + k * stagger;
                    Py.D(tc["params"])["grow"] = g;
                }
                perActor.Add(mm);
            }
            item.motion = perActor[0].Count > 0 ? perActor[0] : new List<object> { new Dictionary<string, object> {
                ["technique"] = "transform_curve", ["params"] = new Dictionary<string, object> { ["pulse"] = 0.25 } } };
            item.extraMotion = nAct > 1 ? perActor.Skip(1).ToList() : null;
            if (windows.Count == 0 && start0 > 0.0)
            {
                var revs = motionList.Select(Py.D).Where(m => Py.S(m, "technique") == "reveal_progress").Select(m => Py.S(Py.D(Py.Get(m, "params")), "mode"));
                if (revs.Any(md => new[] { "dissolve", "disappear", "vanish", "burst", "decay", "fade" }.Contains(md)))
                {
                    double tot = EnvTotal(env);
                    for (int k = 0; k < nAct; k++) windows.Add(new[] { start0, start0 + (tot > 0 ? tot : 9.0) + 0.1 });
                }
            }
            if (windows.Count > 0) item.windows = windows;
            return item;
        }

        // ------------------------------------------------------------------ point assets
        static double[] RotateYDeg(double[] p, double deg)
        {
            double a = deg * Math.PI / 180.0;
            return new[] { p[0] * Math.Cos(a) + p[2] * Math.Sin(a), p[1], -p[0] * Math.Sin(a) + p[2] * Math.Cos(a) };
        }

        static readonly Dictionary<string, List<double[]>> PcacheCache = new Dictionary<string, List<double[]>>();

        /// <summary>tcp.load_pcache (ASCII .pcache), subsampled with random.Random(7).sample.</summary>
        public static List<double[]> LoadPcache(string path, int maxPoints, int seed = 7)
        {
            if (!PcacheCache.TryGetValue(path, out var all))
            {
                all = new List<double[]>();
                var props = new List<string>();
                using (var sr = new StreamReader(path, Encoding.UTF8))
                {
                    string line;
                    while ((line = sr.ReadLine()) != null)
                    {
                        string s = line.Trim();
                        if (s.StartsWith("property")) { var parts = s.Split((char[])null, StringSplitOptions.RemoveEmptyEntries); props.Add(parts[parts.Length - 1]); }
                        if (s == "end_header") break;
                    }
                    int ix = props.IndexOf("position.x"); if (ix < 0) ix = 0;
                    while ((line = sr.ReadLine()) != null)
                    {
                        var parts = line.Split((char[])null, StringSplitOptions.RemoveEmptyEntries);
                        if (parts.Length < ix + 3) continue;
                        if (double.TryParse(parts[ix], NumberStyles.Float, CultureInfo.InvariantCulture, out var x) &&
                            double.TryParse(parts[ix + 1], NumberStyles.Float, CultureInfo.InvariantCulture, out var y) &&
                            double.TryParse(parts[ix + 2], NumberStyles.Float, CultureInfo.InvariantCulture, out var z))
                            all.Add(new[] { x, y, z });
                    }
                }
                PcacheCache[path] = all;
            }
            if (all.Count > maxPoints) return new PyRandom(seed).Sample(all, maxPoints);
            return all;
        }

        /// <summary>tcp.sdf_surface_points (Unity .vf VF_F scalar field).</summary>
        public static List<double[]> SdfSurfacePoints(string path, double boxSize, double shell, int maxPoints, int seed = 7)
        {
            var pts = new List<double[]>();
            using (var br = new BinaryReader(File.OpenRead(path)))
            {
                if (new string(br.ReadChars(4)) != "VF_F") throw new InvalidDataException("not a scalar .vf: " + path);
                int nx = br.ReadUInt16(), ny = br.ReadUInt16(), nz = br.ReadUInt16();
                var vals = new float[nx * ny * nz];
                for (int i = 0; i < vals.Length; i++) vals[i] = br.ReadSingle();
                for (int k = 0; k < nz; k++)
                    for (int j = 0; j < ny; j++)
                    {
                        int b = (k * ny + j) * nx;
                        for (int i = 0; i < nx; i++)
                            if (Math.Abs(vals[b + i]) < shell)
                                pts.Add(new[] { (i + 0.5) / nx - 0.5, (j + 0.5) / ny - 0.5, (k + 0.5) / nz - 0.5 });
                    }
            }
            if (pts.Count > maxPoints) pts = new PyRandom(seed).Sample(pts, maxPoints);
            return pts.Select(p => new[] { p[0] * boxSize, p[1] * boxSize, p[2] * boxSize }).ToList();
        }
    }
}
