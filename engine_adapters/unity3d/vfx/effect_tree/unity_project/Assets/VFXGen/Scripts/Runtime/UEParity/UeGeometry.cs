using System;
using System.Collections.Generic;
using System.IO;

namespace VFXGen.UEParity
{
    /// <summary>Mesh in UE local space (cm). Normals are optional: null = engine recompute.</summary>
    public sealed class MeshData
    {
        public string name;
        public readonly List<V3> pos = new List<V3>();
        public List<V3> nrm;
        public readonly List<double> u = new List<double>(), v = new List<double>();
        public readonly List<int> tris = new List<int>();
        /// <summary>Per-section triangle ranges (start, count) for imported multi-section meshes.</summary>
        public List<int[]> sections;
        /// <summary>Degenerate-quad point cloud (needs the points/sixway shader to expand).</summary>
        public bool pointCloud;

        public int AddVertex(V3 p, double uu, double vv)
        {
            pos.Add(p); u.Add(uu); v.Add(vv);
            return pos.Count - 1;
        }

        public void Tri(int a, int b, int c) { tris.Add(a); tris.Add(b); tris.Add(c); }

        public void Bounds(out V3 origin, out V3 extent)
        {
            if (pos.Count == 0) { origin = extent = new V3(0, 0, 0); return; }
            double x0 = double.MaxValue, y0 = double.MaxValue, z0 = double.MaxValue;
            double x1 = double.MinValue, y1 = double.MinValue, z1 = double.MinValue;
            foreach (var p in pos)
            {
                x0 = Math.Min(x0, p.x); y0 = Math.Min(y0, p.y); z0 = Math.Min(z0, p.z);
                x1 = Math.Max(x1, p.x); y1 = Math.Max(y1, p.y); z1 = Math.Max(z1, p.z);
            }
            origin = new V3((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2);
            extent = new V3((x1 - x0) / 2, (y1 - y0) / 2, (z1 - z0) / 2);
        }
    }

    /// <summary>
    /// Port of tree_compile_points.py's mesh builders plus the compiler's arc mesh, and a reader for
    /// the meshes exported from the UE project (export_ue_assets.py → .uem). Everything stays in UE
    /// local centimetres; the Unity layer converts once.
    /// </summary>
    public static class UeGeometry
    {
        // ------------------------------------------------------------------ exported UE meshes
        static readonly Dictionary<string, MeshData> UemCache = new Dictionary<string, MeshData>();

        public static MeshData LoadUem(string path)
        {
            if (UemCache.TryGetValue(path, out var cached)) return cached;
            var m = new MeshData { name = Path.GetFileNameWithoutExtension(path), nrm = new List<V3>(), sections = new List<int[]>() };
            using (var br = new BinaryReader(File.OpenRead(path)))
            {
                if (new string(br.ReadChars(4)) != "UEM1") throw new InvalidDataException("not a .uem: " + path);
                int nsec = br.ReadInt32();
                for (int s = 0; s < nsec; s++)
                {
                    int nv = br.ReadInt32(), ni = br.ReadInt32();
                    int baseV = m.pos.Count;
                    var p = new V3[nv];
                    for (int k = 0; k < nv; k++) p[k] = new V3(br.ReadSingle(), br.ReadSingle(), br.ReadSingle());
                    var n = new V3[nv];
                    for (int k = 0; k < nv; k++) n[k] = new V3(br.ReadSingle(), br.ReadSingle(), br.ReadSingle());
                    for (int k = 0; k < nv; k++)
                    {
                        double uu = br.ReadSingle(), vv = br.ReadSingle();
                        m.AddVertex(p[k], uu, vv);
                        m.nrm.Add(n[k]);
                    }
                    int start = m.tris.Count;
                    for (int k = 0; k < ni; k++) m.tris.Add(baseV + br.ReadInt32());
                    m.sections.Add(new[] { start, ni });
                }
            }
            UemCache[path] = m;
            return m;
        }

        // ------------------------------------------------------------------ point cloud
        /// <summary>make_point_cloud_mesh: 4 coincident vertices per point, UV0 = corner.</summary>
        public static MeshData PointCloud(string name, IList<V3> pts)
        {
            var m = new MeshData { name = name, pointCloud = true };
            var corners = new[] { (0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0) };
            foreach (var p in pts)
            {
                int b = m.pos.Count;
                foreach (var (cu, cv) in corners) m.AddVertex(p, cu, cv);
                m.Tri(b, b + 1, b + 2);
                m.Tri(b, b + 2, b + 3);
            }
            return m;
        }

        // ------------------------------------------------------------------ bezier
        public static V3 CubicBezier(V3 p0, V3 p1, V3 p2, V3 p3, double t)
        {
            double u = 1.0 - t;
            return new V3(
                u * u * u * p0.x + 3 * u * u * t * p1.x + 3 * u * t * t * p2.x + t * t * t * p3.x,
                u * u * u * p0.y + 3 * u * u * t * p1.y + 3 * u * t * t * p2.y + t * t * t * p3.y,
                u * u * u * p0.z + 3 * u * u * t * p1.z + 3 * u * t * t * p2.z + t * t * t * p3.z);
        }

        /// <summary>tree_compile_b._bez on raw tuples (tree metres).</summary>
        public static double[] Bez(IList<double[]> c, double t)
        {
            double u = 1.0 - t;
            var r = new double[3];
            for (int i = 0; i < 3; i++)
                r[i] = Math.Pow(u, 3) * c[0][i] + 3 * u * u * t * c[1][i] + 3 * u * t * t * c[2][i] + Math.Pow(t, 3) * c[3][i];
            return r;
        }

        /// <summary>tcp.cubic_bezier on tree-metre tuples (u*u*u form, as the Python).</summary>
        public static double[] CubicBezierM(double[] p0, double[] p1, double[] p2, double[] p3, double t)
        {
            double u = 1.0 - t;
            var r = new double[3];
            for (int i = 0; i < 3; i++)
                r[i] = u * u * u * p0[i] + 3 * u * u * t * p1[i] + 3 * u * t * t * p2[i] + t * t * t * p3[i];
            return r;
        }

        static List<V3> JagSub(PyRandom rnd, V3 p0, V3 p1, int level, double amp)
        {
            if (level == 0) return new List<V3> { p0 };
            V3 mid = (p0 + p1) * 0.5;
            V3 d = p1 - p0;
            double ln = d.Length; if (ln == 0) ln = 1.0;
            var side = new V3(0.0, -d.z / ln, d.y / ln);
            double off = (rnd.Random() - 0.5) * 2.0 * amp * ln;
            double off2 = (rnd.Random() - 0.5) * 1.2 * amp * ln;
            mid = new V3(mid.x, mid.y + side.y * off, mid.z + side.z * off + off2);
            var r = JagSub(rnd, p0, mid, level - 1, amp * 0.55);
            r.AddRange(JagSub(rnd, mid, p1, level - 1, amp * 0.55));
            return r;
        }

        static List<V3> JagPolyline(List<V3> pts, double jag, int seed, int depth)
        {
            if (jag <= 0) return new List<V3>(pts);
            var rnd = new PyRandom(seed);
            var outp = new List<V3> { pts[0] };
            for (int i = 0; i + 1 < pts.Count; i++)
            {
                outp.AddRange(JagSub(rnd, pts[i], pts[i + 1], depth, jag));
                outp.Add(pts[i + 1]);
            }
            return outp;
        }

        /// <summary>agent_ext.make_polyline_ribbon_mesh: a ribbon along given points (UE cm), same side vector and UVs as BezierRibbon.</summary>
        public static MeshData PolylineRibbon(string name, IList<V3> pts, double widthCm, Func<double, double> widthCurve, double uRepeat = 1.0)
        {
            var m = new MeshData { name = name };
            int segs = pts.Count - 1;
            var view = new V3(1, 0, 0);
            var corner = new List<V3>();
            for (int i = 0; i <= segs; i++)
            {
                double t = i / (double)segs;
                V3 p = pts[i];
                V3 p2 = i < segs ? pts[i + 1] : pts[i] * 2.0 - pts[i - 1];
                V3 tan = p2 - p;
                double ln = tan.Length; if (ln == 0) ln = 1.0;
                tan = tan / ln;
                var side = new V3(tan.y * view.z - tan.z * view.y, tan.z * view.x - tan.x * view.z, tan.x * view.y - tan.y * view.x);
                double sl = side.Length; if (sl == 0) sl = 1.0;
                side = side / sl;
                double w = widthCm * (widthCurve != null ? widthCurve(t) : 1.0);
                corner.Add(p + side * (w * -0.5));
                corner.Add(p + side * (w * 0.5));
            }
            for (int i = 0; i < segs; i++)
            {
                double u0 = (i / (double)segs) * uRepeat, u1 = ((i + 1) / (double)segs) * uRepeat;
                int a = m.AddVertex(corner[2 * i], u0, 0.0);
                int b = m.AddVertex(corner[2 * i + 1], u0, 1.0);
                int c = m.AddVertex(corner[2 * i + 3], u1, 1.0);
                int d = m.AddVertex(corner[2 * i + 2], u1, 0.0);
                m.Tri(a, b, c); m.Tri(a, c, d);
            }
            return m;
        }

        public static MeshData BezierRibbon(string name, IList<V3> ctrl, double widthCm, int segs,
            Func<double, double> widthCurve, double uRepeat = 1.0, double jag = 0.0, int jagSeed = 0)
        {
            var m = new MeshData { name = name };
            V3 P0 = ctrl[0], P1 = ctrl[1], P2 = ctrl[2], P3 = ctrl[3];
            List<V3> jagged = null;
            if (jag > 0)
            {
                const int coarse = 8;
                var sampled = new List<V3>();
                for (int i = 0; i <= coarse; i++) sampled.Add(CubicBezier(P0, P1, P2, P3, i / (double)coarse));
                jagged = JagPolyline(sampled, jag, jagSeed, 4);
                segs = jagged.Count - 1;
            }
            var view = new V3(1, 0, 0);
            for (int i = 0; i <= segs; i++)
            {
                double t = i / (double)segs;
                V3 p = jagged != null ? jagged[i] : CubicBezier(P0, P1, P2, P3, t);
                V3 p2 = jagged != null ? jagged[Math.Min(i + 1, segs)] : CubicBezier(P0, P1, P2, P3, Math.Min(1.0, t + 1e-3));
                V3 tan = p2 - p;
                double ln = tan.Length; if (ln == 0) ln = 1.0;
                tan = tan / ln;
                var side = new V3(tan.y * view.z - tan.z * view.y, tan.z * view.x - tan.x * view.z, tan.x * view.y - tan.y * view.x);
                double sl = side.Length; if (sl == 0) sl = 1.0;
                side = side / sl;
                double w = widthCm * (widthCurve != null ? widthCurve(t) : 1.0);
                foreach (double s in new[] { -0.5, 0.5 })
                    m.pos.Add(p + side * (w * s));
            }
            // quads share corner vertices in UE; UVs differ per instance, so emit per-quad vertices
            var corner = new List<V3>(m.pos);
            m.pos.Clear();
            for (int i = 0; i < segs; i++)
            {
                double u0 = (i / (double)segs) * uRepeat, u1 = ((i + 1) / (double)segs) * uRepeat;
                int a = m.AddVertex(corner[2 * i], u0, 0.0);
                int b = m.AddVertex(corner[2 * i + 1], u0, 1.0);
                int c = m.AddVertex(corner[2 * i + 3], u1, 1.0);
                int d = m.AddVertex(corner[2 * i + 2], u1, 0.0);
                m.Tri(a, b, c); m.Tri(a, c, d);
            }
            return m;
        }

        // ------------------------------------------------------------------ lightning
        public static MeshData Lightning(string name, V3 A, V3 B, double widthCm, double jagFrac, int depth, int branches, int seed)
        {
            var rnd = new PyRandom(seed);
            var m = new MeshData { name = name };

            List<V3> Sub(V3 p0, V3 p1, int level, double amp)
            {
                if (level == 0) return new List<V3> { p0 };
                V3 mid = (p0 + p1) * 0.5;
                V3 d = p1 - p0;
                double ln = d.Length; if (ln == 0) ln = 1.0;
                var side = new V3(d.y * 0.0 - d.z * 0.0, d.z * 1.0 - d.x * 0.0, d.x * 0.0 - d.y * 1.0);
                double sl = side.Length; if (sl == 0) sl = 1.0;
                double off = (rnd.Random() - 0.5) * 2.0 * amp * ln;
                double off2 = (rnd.Random() - 0.5) * 1.2 * amp * ln;
                mid = new V3(mid.x, mid.y + side.y / sl * off, mid.z + side.z / sl * off + off2);
                var r = Sub(p0, mid, level - 1, amp * 0.55);
                r.AddRange(Sub(mid, p1, level - 1, amp * 0.55));
                return r;
            }

            void Ribbon(List<V3> pts, double w0, double u0, double u1)
            {
                int n = pts.Count;
                var rows = new List<(V3 a, V3 b, double u)>();
                for (int i = 0; i < n; i++)
                {
                    double t = i / (double)Math.Max(n - 1, 1);
                    int j = Math.Min(i, n - 2);
                    V3 d = pts[j + 1] - pts[j];
                    double ln = d.Length; if (ln == 0) ln = 1.0;
                    var side = new V3(0.0, -d.z / ln, d.y / ln);
                    double w = w0 * (0.55 + 0.9 * Math.Sin(Math.PI * Math.Min(Math.Max(t, 0.04), 0.96)));
                    V3 p = pts[i];
                    rows.Add((new V3(p.x, p.y + side.y * w * -0.5, p.z + side.z * w * -0.5),
                              new V3(p.x, p.y + side.y * w * 0.5, p.z + side.z * w * 0.5), u0 + (u1 - u0) * t));
                }
                for (int i = 0; i < n - 1; i++)
                {
                    var r0 = rows[i]; var r1 = rows[i + 1];
                    int a = m.AddVertex(r0.a, r0.u, 0.0), b = m.AddVertex(r0.b, r0.u, 1.0);
                    int c = m.AddVertex(r1.b, r1.u, 1.0), d = m.AddVertex(r1.a, r1.u, 0.0);
                    m.Tri(a, b, c); m.Tri(a, c, d);
                }
            }

            var trunk = Sub(A, B, depth, jagFrac);
            trunk.Add(B);
            Ribbon(trunk, widthCm, 0.0, 1.0);
            for (int k = 0; k < branches; k++)
            {
                int i = (int)rnd.RandInt(trunk.Count / 4, 3 * trunk.Count / 4);
                V3 p0 = trunk[i];
                var d = new V3(rnd.Random() - 0.5, rnd.Random() - 0.5, (rnd.Random() - 0.5) - 0.4);
                double ln = d.Length; if (ln == 0) ln = 1.0;
                double reach = 0.35 * (B - A).Length;
                V3 p1 = p0 + d / ln * reach;
                var br = Sub(p0, p1, Math.Max(depth - 2, 2), jagFrac);
                br.Add(p1);
                Ribbon(br, widthCm * 0.45, 0.3, 1.0);
            }
            return m;
        }

        // ------------------------------------------------------------------ shapes
        public static MeshData Star(string name, int points = 5, double rOut = 50.0, double rIn = 20.0)
        {
            var m = new MeshData { name = name };
            var ring = new List<(V3 p, double u, double v)>();
            for (int k = 0; k < points * 2; k++)
            {
                double ang = Math.PI / 2 + k * Math.PI / points;
                double rr = k % 2 == 0 ? rOut : rIn;
                ring.Add((new V3(0.0, Math.Cos(ang) * rr, Math.Sin(ang) * rr),
                          0.5 + 0.5 * Math.Cos(ang) * rr / rOut, 0.5 - 0.5 * Math.Sin(ang) * rr / rOut));
            }
            int n = ring.Count;
            for (int k = 0; k < n; k++)
            {
                var r0 = ring[k]; var r1 = ring[(k + 1) % n];
                int c = m.AddVertex(new V3(0, 0, 0), 0.5, 0.5);
                int a = m.AddVertex(r0.p, r0.u, r0.v), b = m.AddVertex(r1.p, r1.u, r1.v);
                m.Tri(c, a, b);
            }
            return m;
        }

        public static MeshData Funnel(string name, int segs = 40, int rows = 24, double profilePow = 1.7,
            double rBottomFrac = 0.12, double twist = 0.0)
        {
            var m = new MeshData { name = name };
            var grid = new V3[rows + 1, segs + 1];
            for (int i = 0; i <= rows; i++)
            {
                double h = i / (double)rows;
                double r = 50.0 * (rBottomFrac + (1.0 - rBottomFrac) * Math.Pow(h, profilePow));
                for (int j = 0; j <= segs; j++)
                {
                    double a = 2.0 * Math.PI * j / segs;
                    grid[i, j] = new V3(Math.Cos(a) * r, Math.Sin(a) * r, (h - 0.5) * 100.0);
                }
            }
            for (int i = 0; i < rows; i++)
                for (int j = 0; j < segs; j++)
                {
                    double tw0 = twist * (i / (double)rows), tw1 = twist * ((i + 1) / (double)rows);
                    double u0 = j / (double)segs + tw0, u1 = (j + 1) / (double)segs + tw0;
                    double u0b = j / (double)segs + tw1, u1b = (j + 1) / (double)segs + tw1;
                    double w0 = 1.0 - i / (double)rows, w1 = 1.0 - (i + 1) / (double)rows;
                    int a = m.AddVertex(grid[i, j], u0, w0), b = m.AddVertex(grid[i, j + 1], u1, w0), c = m.AddVertex(grid[i + 1, j + 1], u1b, w1);
                    m.Tri(a, b, c);
                    a = m.AddVertex(grid[i, j], u0, w0); b = m.AddVertex(grid[i + 1, j + 1], u1b, w1); c = m.AddVertex(grid[i + 1, j], u0b, w1);
                    m.Tri(a, b, c);
                }
            return m;
        }

        public static MeshData Torus(string name, double major = 50.0, double minor = 12.0, int segs = 48, int sides = 12)
        {
            var m = new MeshData { name = name };
            var grid = new V3[segs + 1, sides + 1];
            for (int j = 0; j <= segs; j++)
            {
                double a = 2.0 * Math.PI * j / segs, ca = Math.Cos(a), sa = Math.Sin(a);
                for (int k = 0; k <= sides; k++)
                {
                    double b = 2.0 * Math.PI * k / sides;
                    double rr = major + minor * Math.Cos(b);
                    grid[j, k] = new V3(ca * rr, sa * rr, minor * Math.Sin(b));
                }
            }
            for (int j = 0; j < segs; j++)
                for (int k = 0; k < sides; k++)
                {
                    double u0 = j / (double)segs, u1 = (j + 1) / (double)segs;
                    double w0 = k / (double)sides, w1 = (k + 1) / (double)sides;
                    int a = m.AddVertex(grid[j, k], u0, w0), b = m.AddVertex(grid[j + 1, k], u1, w0), c = m.AddVertex(grid[j + 1, k + 1], u1, w1);
                    m.Tri(a, b, c);
                    a = m.AddVertex(grid[j, k], u0, w0); b = m.AddVertex(grid[j + 1, k + 1], u1, w1); c = m.AddVertex(grid[j, k + 1], u0, w1);
                    m.Tri(a, b, c);
                }
            return m;
        }

        public static MeshData Helix(string name, double radiusCm, double heightCm, double turns, double widthCm,
            int segs, double taper, double z0Cm = 0.0)
        {
            var m = new MeshData { name = name };
            var rows = new List<(V3 lo, V3 hi, double t)>();
            for (int i = 0; i <= segs; i++)
            {
                double t = i / (double)segs, a = 2.0 * Math.PI * turns * t, r = radiusCm * (1.0 - taper * t), z = z0Cm + heightCm * t;
                rows.Add((new V3(Math.Cos(a) * r, Math.Sin(a) * r, z - widthCm * 0.5),
                          new V3(Math.Cos(a) * r, Math.Sin(a) * r, z + widthCm * 0.5), t));
            }
            for (int i = 0; i < segs; i++)
            {
                var r0 = rows[i]; var r1 = rows[i + 1];
                int a = m.AddVertex(r0.lo, r0.t, 1.0), b = m.AddVertex(r1.lo, r1.t, 1.0), c = m.AddVertex(r1.hi, r1.t, 0.0);
                m.Tri(a, b, c);
                a = m.AddVertex(r0.lo, r0.t, 1.0); b = m.AddVertex(r1.hi, r1.t, 0.0); c = m.AddVertex(r0.hi, r0.t, 0.0);
                m.Tri(a, b, c);
            }
            return m;
        }

        public static MeshData FacingQuad(string name, double sizeCm = 100.0)
        {
            var m = new MeshData { name = name };
            double h = sizeCm * 0.5;
            var vs = new[] { new V3(0, -h, -h), new V3(0, h, -h), new V3(0, h, h), new V3(0, -h, h) };
            var uvs = new[] { (0.0, 1.0), (1.0, 1.0), (1.0, 0.0), (0.0, 0.0) };
            foreach (var tri in new[] { new[] { 0, 2, 1 }, new[] { 0, 3, 2 } })
            {
                int a = m.AddVertex(vs[tri[0]], uvs[tri[0]].Item1, uvs[tri[0]].Item2);
                int b = m.AddVertex(vs[tri[1]], uvs[tri[1]].Item1, uvs[tri[1]].Item2);
                int c = m.AddVertex(vs[tri[2]], uvs[tri[2]].Item1, uvs[tri[2]].Item2);
                m.Tri(a, b, c);
            }
            return m;
        }

        /// <summary>tree_compile_b.make_arc_mesh: crescent in the YZ plane, normal +X.</summary>
        public static MeshData Arc(string name, double radius = 120.0, double width = 42.0, double a0Deg = -95.0,
            double a1Deg = 95.0, int segs = 72)
        {
            var m = new MeshData { name = name };
            double a0 = a0Deg * Math.PI / 180.0, a1 = a1Deg * Math.PI / 180.0;
            var corner = new List<V3>();
            for (int i = 0; i <= segs; i++)
            {
                double uu = i / (double)segs, ang = a0 + (a1 - a0) * uu;
                double half = 0.5 * width * Math.Pow(Math.Max(1.0 - uu, 0.0), 0.45);
                foreach (double r in new[] { radius - half, radius + half })
                    corner.Add(new V3(0.0, r * Math.Cos(ang), r * Math.Sin(ang)));
            }
            for (int i = 0; i < segs; i++)
            {
                double u0 = i / (double)segs, u1 = (i + 1) / (double)segs;
                int a = m.AddVertex(corner[2 * i], u0, 0.0), b = m.AddVertex(corner[2 * i + 1], u0, 1.0);
                int c = m.AddVertex(corner[2 * i + 3], u1, 1.0), d = m.AddVertex(corner[2 * i + 2], u1, 0.0);
                m.Tri(a, b, c); m.Tri(a, c, d);
            }
            return m;
        }
    }
}
