# -*- coding: utf-8 -*-
"""Runtime GDScript helpers for geometry, written once per tree (prefix geo_): UE rotation to Godot basis and the
per-frame transform keys.
"""

RUNTIME = r'''func geo_basis(roll: float, pitch: float, yaw: float, s: Vector3) -> Basis:
	var sr := sin(deg_to_rad(roll))
	var cr := cos(deg_to_rad(roll))
	var sp := sin(deg_to_rad(pitch))
	var cp := cos(deg_to_rad(pitch))
	var sy := sin(deg_to_rad(yaw))
	var cy := cos(deg_to_rad(yaw))
	var xa := Vector3(cp * cy, cp * sy, sp)
	var ya := Vector3(sr * sp * cy - cr * sy, sr * sp * sy + cr * cy, -sr * cp)
	var za := Vector3(-(cr * sp * cy + sr * sy), cy * sr - cr * sp * sy, cr * cp)
	return Basis(Vector3(xa.x, xa.z, xa.y) * s.x, Vector3(za.x, za.z, za.y) * s.z, Vector3(ya.x, ya.z, ya.y) * s.y)


func geo_apply(g: Dictionary, t: float) -> void:
	var nodes: Array = g.nodes
	for k in nodes.size():
		var nd := nodes[k] as Node3D
		if nd == null:
			continue
		var w: Vector2 = g.win[k]
		if w.x >= 0.0:
			nd.visible = t >= w.x and t < w.y
		if g.has('koff') and int(g.koff[k]) >= 0:
			var kd: PackedFloat32Array = g.keys
			var ft := clampf(t * 10.0, 0.0, 30.0)
			var i0 := mini(int(floor(ft)), 29)
			var kw := ft - float(i0)
			var ka := int(g.koff[k]) + i0 * 7
			var kb := ka + 7
			var kl := Vector3(lerpf(kd[ka], kd[kb], kw), lerpf(kd[ka + 1], kd[kb + 1], kw), lerpf(kd[ka + 2], kd[kb + 2], kw))
			nd.transform = Transform3D(geo_basis(lerpf(kd[ka + 3], kd[kb + 3], kw), lerpf(kd[ka + 4], kd[kb + 4], kw), lerpf(kd[ka + 5], kd[kb + 5], kw),
					Vector3(g.scl[k]) * lerpf(kd[ka + 6], kd[kb + 6], kw)), Vector3(kl.x, kl.z, kl.y) / 100.0)
			continue
		var m: Dictionary = g.mot[k]
		if m.is_empty() and bool(g.get('placed', false)):
			continue
		var bl: Vector3 = g.loc[k]
		var br: Vector3 = g.rot[k]
		var roll := br.x
		var pitch := br.y
		var yaw := br.z
		var sd := float(m.get('spin', 0.0)) * 360.0 * t / 3.0
		var ax := String(m.get('axis', 'yaw'))
		if ax == 'roll':
			roll += sd
		elif ax == 'pitch':
			pitch += sd
		else:
			yaw += sd
		if m.has('swing'):
			var sw: Dictionary = m.swing
			var a := float(sw.get('deg', 30.0)) * sin(TAU * t / max(float(sw.get('period', 1.2)), 0.05))
			var sax := String(sw.get('axis', 'yaw'))
			if sax == 'roll':
				roll += a
			elif sax == 'pitch':
				pitch += a
			else:
				yaw += a
		var s := 1.0 + float(m.get('pulse', 0.0)) * sin(t * TAU / 1.5)
		if m.has('grow'):
			var gr: Dictionary = m.grow
			var g0 := float(gr.get('from', 0.2))
			var g1 := float(gr.get('to', 1.0))
			var gk := clampf((t - float(gr.get('delay', 0.0))) / max(float(gr.get('duration', 1.5)), 0.001), 0.0, 1.0)
			if String(gr.get('ease', '')) == 'out':
				gk = 1.0 - pow(1.0 - gk, 2.6)
			s *= g0 + (g1 - g0) * gk
		var lx := bl.x
		var ly := bl.y
		var lz := bl.z
		if m.has('orbit'):
			var ob: Dictionary = m.orbit
			var a := float(ob.a0) + float(ob.w) * t
			if bool(ob.face):
				yaw += rad_to_deg(float(ob.w) * t)
			var rr := maxf(4.0, float(ob.r) - float(ob.inward) * t)
			if bool(ob.vertical):
				ly = float(ob.cx) + rr * cos(a)
				lz = float(ob.cy) + rr * sin(a)
			else:
				lx = float(ob.cx) + rr * cos(a)
				ly = float(ob.cy) + rr * sin(a)
				lz = bl.z + float(ob.bob) * sin(2.0 * a)
		if m.has('drift'):
			var dv: Vector3 = m.drift
			var dk := float(m.get('decay', 0.0))
			var fac := t if dk <= 0.0 else (1.0 - exp(-dk * t)) / dk
			lx += dv.x * fac
			ly += dv.y * fac
			lz += dv.z * fac
		if m.has('arc'):
			var ar: Dictionary = m.arc
			var st: Vector3 = ar.start
			var kk := clampf((t - float(ar.delay)) / max(float(ar.flight), 0.001), 0.0, 1.0)
			lx = st.x + (bl.x - st.x) * kk
			ly = st.y + (bl.y - st.y) * kk
			lz = st.z + (bl.z - st.z) * kk + float(ar.lift) * 4.0 * kk * (1.0 - kk)
		nd.transform = Transform3D(geo_basis(roll, pitch, yaw, Vector3(g.scl[k]) * s), Vector3(lx, lz, ly) / 100.0)
	g.placed = true


func geo_env(g: Dictionary, t: float) -> void:
	var mats: Array = g.get('mats', [])
	var envs: Array = g.get('envs', [])
	for k in mats.size():
		var m := mats[k] as ShaderMaterial
		if m == null:
			continue
		var ed: Dictionary = envs[k]
		m.set_shader_parameter('env', _env(ed, t))
		m.set_shader_parameter('t_el', t - float(ed.start))


func geo_tick(e: Dictionary, t: float, delta: float) -> void:
	var g: Dictionary = e.geo
	if not bool(g.get('ready', false)):
		g.ready = true
		if bool(g.get('drop_mat', false)) and e.has('node'):
			(e.node as GeometryInstance3D).material_override = null
	if bool(g.get('anim', false)):
		geo_apply(g, t)
	geo_env(g, t)
'''
