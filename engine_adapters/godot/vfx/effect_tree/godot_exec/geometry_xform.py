# -*- coding: utf-8 -*-
"""UE rotations, matrices and quaternions in pure Python (same formulas as UE 5.7), and the conversion from UE
local space to Godot.
"""
import math

def _norm(v):
    l = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    return (v[0] / l, v[1] / l, v[2] / l) if l > 1e-8 else (0.0, 0.0, 0.0)


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def rot_axes(roll, pitch, yaw):
    sr, cr = math.sin(math.radians(roll)), math.cos(math.radians(roll))
    sp, cp = math.sin(math.radians(pitch)), math.cos(math.radians(pitch))
    sy, cy = math.sin(math.radians(yaw)), math.cos(math.radians(yaw))
    x = (cp * cy, cp * sy, sp)
    y = (sr * sp * cy - cr * sy, sr * sp * sy + cr * cy, -sr * cp)
    z = (-(cr * sp * cy + sr * sy), cy * sr - cr * sp * sy, cr * cp)
    return x, y, z


def matrix_to_rotator(x, y, z):
    pitch = math.degrees(math.atan2(x[2], math.sqrt(x[0] * x[0] + x[1] * x[1])))
    yaw = math.degrees(math.atan2(x[1], x[0]))
    _, sy_axis, _ = rot_axes(0.0, pitch, yaw)
    roll = math.degrees(math.atan2(_dot(z, sy_axis), _dot(y, sy_axis)))
    return roll, pitch, yaw


def rotator_to_quat(roll, pitch, yaw):
    h = math.pi / 360.0
    sp, cp = math.sin(math.fmod(pitch, 360.0) * h), math.cos(math.fmod(pitch, 360.0) * h)
    sy, cy = math.sin(math.fmod(yaw, 360.0) * h), math.cos(math.fmod(yaw, 360.0) * h)
    sr, cr = math.sin(math.fmod(roll, 360.0) * h), math.cos(math.fmod(roll, 360.0) * h)
    return (cr * sp * sy - sr * cp * cy, -cr * sp * cy - sr * cp * sy, cr * cp * sy - sr * sp * cy, cr * cp * cy + sr * sp * sy)


def _norm_axis(a):
    a = math.fmod(a, 360.0)
    if a < 0:
        a += 360.0
    if a > 180.0:
        a -= 360.0
    return a


def quat_to_rotator(q):
    X, Y, Z, W = q
    sing = Z * X - W * Y
    yaw_y = 2.0 * (W * Z + X * Y)
    yaw_x = 1.0 - 2.0 * (Y * Y + Z * Z)
    th = 0.4999995
    if abs(sing) > th:
        yaw_y = 0.0 if abs(yaw_y) < 1e-6 else yaw_y
        yaw_x = 0.0 if abs(yaw_x) < 1e-6 else yaw_x
    if sing < -th:
        pitch = -90.0
        yaw = math.degrees(math.atan2(yaw_y, yaw_x))
        roll = _norm_axis(-yaw - 2.0 * math.degrees(math.atan2(X, W)))
    elif sing > th:
        pitch = 90.0
        yaw = math.degrees(math.atan2(yaw_y, yaw_x))
        roll = _norm_axis(yaw - 2.0 * math.degrees(math.atan2(X, W)))
    else:
        pitch = math.degrees(math.asin(max(-1.0, min(1.0, 2.0 * sing))))
        yaw = math.degrees(math.atan2(yaw_y, yaw_x))
        roll = math.degrees(math.atan2(-2.0 * (W * X + Y * Z), 1.0 - 2.0 * (X * X + Y * Y)))
    return roll, pitch, yaw


def _qmul(a, b):
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return (aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw,
            aw * bw - ax * bx - ay * by - az * bz)


def compose(a, b):
    return quat_to_rotator(_qmul(rotator_to_quat(*b), rotator_to_quat(*a)))


def negate(r):
    x, y, z, w = rotator_to_quat(*r)
    return quat_to_rotator((-x, -y, -z, w))


def actor_readback(r):
    return quat_to_rotator(rotator_to_quat(*r))


def make_rot_from_z(z):
    nz = _norm(z)
    up = (0.0, 0.0, 1.0) if abs(nz[2]) < 1.0 - 1e-4 else (1.0, 0.0, 0.0)
    nx = _norm(_cross(up, nz))
    ny = _cross(nz, nx)
    return matrix_to_rotator(nx, ny, nz)


def make_rot_from_zx(z, x):
    nz = _norm(z)
    nrm = _norm(x)
    if abs(abs(_dot(nz, nrm)) - 1.0) < 1e-8:
        nrm = (0.0, 0.0, 1.0) if abs(nz[2]) < 1.0 - 1e-4 else (1.0, 0.0, 0.0)
    ny = _norm(_cross(nz, nrm))
    nx = _cross(ny, nz)
    return matrix_to_rotator(nx, ny, nz)


# ---------------------------------------------------------------- UE → Godot
def u2ue_cm(p, scale_cm=100.0):
    return (-float(p[2]) * scale_cm, float(p[0]) * scale_cm, float(p[1]) * scale_cm)


def ue2g(v):
    return (v[0] / 100.0, v[2] / 100.0, v[1] / 100.0)


def godot_basis(rot, scale3):
    x, y, z = rot_axes(*rot)
    sx, sy, sz = scale3
    c0 = (x[0] * sx, x[2] * sx, x[1] * sx)        # Godot x = UE X
    c1 = (z[0] * sz, z[2] * sz, z[1] * sz)        # Godot y = UE Z
    c2 = (y[0] * sy, y[2] * sy, y[1] * sy)        # Godot z = UE Y
    return c0, c1, c2


def gd_basis(rot, scale3):
    c0, c1, c2 = godot_basis(rot, scale3)
    f = lambda c: "Vector3(%.6f, %.6f, %.6f)" % c
    return f"Basis({f(c0)}, {f(c1)}, {f(c2)})"


def mesh_frame(verts_ue):
    lo = [min(v[i] for v in verts_ue) for i in range(3)]
    hi = [max(v[i] for v in verts_ue) for i in range(3)]
    ext = [max((hi[i] - lo[i]) / 2.0, 1e-3) for i in range(3)]
    org = [(hi[i] + lo[i]) / 2.0 for i in range(3)]
    long_i = max(range(3), key=lambda i: ext[i])
    thin_i = min(range(3), key=lambda i: ext[i])
    if thin_i == long_i:
        thin_i = (long_i + 1) % 3
    axes = [(1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)]
    sign = -1.0 if org[long_i] < 0 else 1.0
    long_axis = tuple(a * sign for a in axes[long_i])
    r = make_rot_from_zx(long_axis, axes[thin_i])
    return {"ext": ext, "origin": org, "long": long_i, "thin": thin_i, "pre_rot": negate(r), "sign": sign,
            "half_len": ext[long_i], "base_gap": max(ext[long_i] - abs(org[long_i]), 0.0), "min": lo, "max": hi}
