using System;
using System.Collections.Generic;
using System.Globalization;

namespace VFXGen.UEParity
{
    /// <summary>Double-precision vector in UE world space (cm, X forward, Y right, Z up).</summary>
    public struct V3
    {
        public double x, y, z;
        public V3(double x, double y, double z) { this.x = x; this.y = y; this.z = z; }
        public static V3 operator +(V3 a, V3 b) => new V3(a.x + b.x, a.y + b.y, a.z + b.z);
        public static V3 operator -(V3 a, V3 b) => new V3(a.x - b.x, a.y - b.y, a.z - b.z);
        public static V3 operator -(V3 a) => new V3(-a.x, -a.y, -a.z);
        public static V3 operator *(V3 a, double s) => new V3(a.x * s, a.y * s, a.z * s);
        public static V3 operator *(double s, V3 a) => new V3(a.x * s, a.y * s, a.z * s);
        public static V3 operator /(V3 a, double s) => new V3(a.x / s, a.y / s, a.z / s);
        public double Dot(V3 b) => x * b.x + y * b.y + z * b.z;
        /// <summary>UE operator^ (same formula in both handednesses).</summary>
        public V3 Cross(V3 b) => new V3(y * b.z - z * b.y, z * b.x - x * b.z, x * b.y - y * b.x);
        public double Length => Math.Sqrt(x * x + y * y + z * z);
        public V3 SafeNormal()
        {
            double sq = x * x + y * y + z * z;
            if (sq == 1.0) return this;
            if (sq < 1e-8) return new V3(0, 0, 0);
            double s = 1.0 / Math.Sqrt(sq);
            return new V3(x * s, y * s, z * s);
        }
        public double this[int i] => i == 0 ? x : i == 1 ? y : z;
        public override string ToString() =>
            string.Format(CultureInfo.InvariantCulture, "({0:0.###},{1:0.###},{2:0.###})", x, y, z);
    }

    /// <summary>FRotator in degrees.</summary>
    public struct Rot
    {
        public double roll, pitch, yaw;
        public Rot(double roll, double pitch, double yaw) { this.roll = roll; this.pitch = pitch; this.yaw = yaw; }
        public static readonly Rot Zero = new Rot(0, 0, 0);
        public override string ToString() =>
            string.Format(CultureInfo.InvariantCulture, "(r{0:0.##},p{1:0.##},y{2:0.##})", roll, pitch, yaw);
    }

    public struct Quat
    {
        public double x, y, z, w;
        public Quat(double x, double y, double z, double w) { this.x = x; this.y = y; this.z = z; this.w = w; }
    }

    /// <summary>
    /// UE math the compiler relies on: FRotationMatrix rows, FMatrix::Rotator, MakeFrom{X,Z,ZX},
    /// ComposeRotators, FRotator↔FQuat round trip, and the Unity↔UE basis change.
    /// </summary>
    public static class UeMath
    {
        const double D2R = Math.PI / 180.0, R2D = 180.0 / Math.PI;

        /// <summary>tcp.unity_to_ue_cm: UE = (-z, x, y) * scale.</summary>
        public static V3 UnityToUe(double x, double y, double z, double scale = 100.0) =>
            new V3(-z * scale, x * scale, y * scale);

        public static V3 UnityToUe(IList<double> p, double scale = 100.0) => UnityToUe(p[0], p[1], p[2], scale);

        /// <summary>Inverse of UnityToUe (tree metres) — used for report locations.</summary>
        public static double[] UeToUnityM(V3 v) => new[] { v.y / 100.0, v.z / 100.0, -v.x / 100.0 };

        /// <summary>Rows of FRotationMatrix(R): images of the local X, Y, Z axes.</summary>
        public static void Axes(Rot r, out V3 X, out V3 Y, out V3 Z)
        {
            double sp = Math.Sin(r.pitch * D2R), cp = Math.Cos(r.pitch * D2R);
            double sy = Math.Sin(r.yaw * D2R), cy = Math.Cos(r.yaw * D2R);
            double sr = Math.Sin(r.roll * D2R), cr = Math.Cos(r.roll * D2R);
            X = new V3(cp * cy, cp * sy, sp);
            Y = new V3(sr * sp * cy - cr * sy, sr * sp * sy + cr * cy, -sr * cp);
            Z = new V3(-(cr * sp * cy + sr * sy), cy * sr - cr * sp * sy, cr * cp);
        }

        /// <summary>v * FRotationMatrix(R).</summary>
        public static V3 Rotate(Rot r, V3 v)
        {
            Axes(r, out var X, out var Y, out var Z);
            return X * v.x + Y * v.y + Z * v.z;
        }

        /// <summary>FMatrix::Rotator() for an orthonormal row basis.</summary>
        public static Rot MatrixToRot(V3 X, V3 Y, V3 Z)
        {
            double pitch = Math.Atan2(X.z, Math.Sqrt(X.x * X.x + X.y * X.y)) * R2D;
            double yaw = Math.Atan2(X.y, X.x) * R2D;
            Axes(new Rot(0, pitch, yaw), out _, out var sY, out _);
            double roll = Math.Atan2(Z.Dot(sY), Y.Dot(sY)) * R2D;
            return new Rot(roll, pitch, yaw);
        }

        public static Rot MakeRotFromX(V3 x)
        {
            V3 nx = x.SafeNormal();
            V3 up = Math.Abs(nx.z) < (1.0 - 1e-4) ? new V3(0, 0, 1) : new V3(1, 0, 0);
            V3 ny = up.Cross(nx).SafeNormal();
            V3 nz = nx.Cross(ny);
            return MatrixToRot(nx, ny, nz);
        }

        public static Rot MakeRotFromZ(V3 z)
        {
            V3 nz = z.SafeNormal();
            V3 up = Math.Abs(nz.z) < (1.0 - 1e-4) ? new V3(0, 0, 1) : new V3(1, 0, 0);
            V3 nx = up.Cross(nz).SafeNormal();
            V3 ny = nz.Cross(nx);
            return MatrixToRot(nx, ny, nz);
        }

        public static Rot MakeRotFromZX(V3 z, V3 x)
        {
            V3 nz = z.SafeNormal();
            V3 norm = x.SafeNormal();
            if (Math.Abs(Math.Abs(nz.Dot(norm)) - 1.0) <= 1e-8)
                norm = Math.Abs(nz.z) < (1.0 - 1e-4) ? new V3(0, 0, 1) : new V3(1, 0, 0);
            V3 ny = nz.Cross(norm).SafeNormal();
            V3 nx = ny.Cross(nz);
            return MatrixToRot(nx, ny, nz);
        }

        /// <summary>UKismetMathLibrary::ComposeRotators(A, B): A applied first, then B.</summary>
        public static Rot Compose(Rot a, Rot b)
        {
            Axes(a, out var ax, out var ay, out var az);
            return Normalize(MatrixToRot(Rotate(b, ax), Rotate(b, ay), Rotate(b, az)));
        }

        /// <summary>UKismetMathLibrary::NegateRotator — componentwise, not the inverse.</summary>
        public static Rot Negate(Rot r) => new Rot(-r.roll, -r.pitch, -r.yaw);

        /// <summary>Inverse rotation (transpose of the row basis).</summary>
        public static Rot Inverse(Rot r)
        {
            Axes(r, out var X, out var Y, out var Z);
            return MatrixToRot(new V3(X.x, Y.x, Z.x), new V3(X.y, Y.y, Z.y), new V3(X.z, Y.z, Z.z));
        }

        public static Rot FindLookAt(V3 from, V3 to) => MakeRotFromX(to - from);

        public static Quat ToQuat(Rot r)
        {
            double h = D2R / 2.0;
            double sp = Math.Sin(Fmod(r.pitch, 360.0) * h), cp = Math.Cos(Fmod(r.pitch, 360.0) * h);
            double sy = Math.Sin(Fmod(r.yaw, 360.0) * h), cy = Math.Cos(Fmod(r.yaw, 360.0) * h);
            double sr = Math.Sin(Fmod(r.roll, 360.0) * h), cr = Math.Cos(Fmod(r.roll, 360.0) * h);
            return new Quat(cr * sp * sy - sr * cp * cy, -cr * sp * cy - sr * cp * sy,
                cr * cp * sy - sr * sp * cy, cr * cp * cy + sr * sp * sy);
        }

        public static Rot FromQuat(Quat q)
        {
            double sing = q.z * q.x - q.w * q.y;
            double yawY = 2.0 * (q.w * q.z + q.x * q.y);
            double yawX = 1.0 - 2.0 * (q.y * q.y + q.z * q.z);
            const double thr = 0.4999995;
            double pitch, yaw, roll;
            if (sing < -thr)
            {
                pitch = -90.0;
                yaw = Math.Atan2(yawY, yawX) * R2D;
                roll = NormalizeAxis(-yaw - 2.0 * Math.Atan2(q.x, q.w) * R2D);
            }
            else if (sing > thr)
            {
                pitch = 90.0;
                yaw = Math.Atan2(yawY, yawX) * R2D;
                roll = NormalizeAxis(yaw - 2.0 * Math.Atan2(q.x, q.w) * R2D);
            }
            else
            {
                pitch = Math.Asin(2.0 * sing) * R2D;
                yaw = Math.Atan2(yawY, yawX) * R2D;
                roll = Math.Atan2(-2.0 * (q.w * q.x + q.y * q.z), 1.0 - 2.0 * (q.x * q.x + q.y * q.y)) * R2D;
            }
            return new Rot(roll, pitch, yaw);
        }

        /// <summary>What get_actor_rotation() returns after set_actor_rotation(r): the quaternion round trip.</summary>
        public static Rot Normalize(Rot r) => FromQuat(ToQuat(r));

        static double Fmod(double a, double b) => a - b * Math.Truncate(a / b);

        public static double NormalizeAxis(double a)
        {
            a = Fmod(a, 360.0);
            if (a < 0) a += 360.0;
            if (a > 180.0) a -= 360.0;
            return a;
        }
    }

    /// <summary>Python-semantics accessors over TreeJson's Dictionary/List/double model.</summary>
    public static class Py
    {
        public static Dictionary<string, object> D(object o) =>
            o as Dictionary<string, object> ?? new Dictionary<string, object>();

        public static List<object> L(object o) => o as List<object> ?? new List<object>();

        public static object Get(Dictionary<string, object> d, string k) =>
            d != null && d.TryGetValue(k, out var v) ? v : null;

        public static bool Has(Dictionary<string, object> d, string k) => d != null && d.ContainsKey(k);

        /// <summary>Python truthiness.</summary>
        public static bool Truthy(object o)
        {
            switch (o)
            {
                case null: return false;
                case bool b: return b;
                case double x: return x != 0.0;
                case string s: return s.Length > 0;
                case List<object> l: return l.Count > 0;
                case Dictionary<string, object> m: return m.Count > 0;
                default: return true;
            }
        }

        /// <summary>a or b (Python short-circuit value).</summary>
        public static object Or(params object[] xs)
        {
            for (int i = 0; i < xs.Length - 1; i++)
                if (Truthy(xs[i])) return xs[i];
            return xs[xs.Length - 1];
        }

        public static double F(object o, double def = 0.0)
        {
            switch (o)
            {
                case null: return def;
                case double x: return x;
                case bool b: return b ? 1.0 : 0.0;
                case string s:
                    return double.TryParse(s, NumberStyles.Float, CultureInfo.InvariantCulture, out var v) ? v : def;
                default: return def;
            }
        }

        public static double F(Dictionary<string, object> d, string k, double def) =>
            d != null && d.TryGetValue(k, out var v) && v != null ? F(v, def) : def;

        /// <summary>int(x): truncation toward zero, as Python's int(float).</summary>
        public static int I(object o, int def = 0) => o == null ? def : (int)Math.Truncate(F(o, def));

        public static int I(Dictionary<string, object> d, string k, int def) =>
            d != null && d.TryGetValue(k, out var v) && v != null ? I(v, def) : def;

        public static string S(object o, string def = null) => o as string ?? def;

        public static string S(Dictionary<string, object> d, string k, string def = null) =>
            d != null && d.TryGetValue(k, out var v) && v is string s ? s : def;

        public static double[] Vec(object o, double[] def = null)
        {
            if (o is List<object> l && l.Count >= 3) return new[] { F(l[0]), F(l[1]), F(l[2]) };
            return def;
        }

        /// <summary>{technique: params} for a technique list (last wins, as a Python dict comprehension).</summary>
        public static Dictionary<string, Dictionary<string, object>> ByTechnique(object list)
        {
            var r = new Dictionary<string, Dictionary<string, object>>();
            foreach (var m in L(list))
            {
                var md = D(m);
                string t = S(md, "technique");
                if (t != null) r[t] = D(Get(md, "params"));
            }
            return r;
        }

        public static Dictionary<string, object> Clone(Dictionary<string, object> d)
        {
            var r = new Dictionary<string, object>();
            foreach (var kv in d) r[kv.Key] = CloneValue(kv.Value);
            return r;
        }

        public static object CloneValue(object v)
        {
            if (v is Dictionary<string, object> d) return Clone(d);
            if (v is List<object> l)
            {
                var r = new List<object>(l.Count);
                foreach (var x in l) r.Add(CloneValue(x));
                return r;
            }
            return v;
        }

        public static List<object> NumList(params double[] xs)
        {
            var l = new List<object>(xs.Length);
            foreach (var x in xs) l.Add(x);
            return l;
        }
    }
}
