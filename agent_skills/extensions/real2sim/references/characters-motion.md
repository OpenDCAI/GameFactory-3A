# Characters and motion

Treat an animated subject as an asset, a rig/skin, a motion sequence, a global
trajectory and a set of contacts. Compare each to current source evidence:
silhouette and proportions; clothing and identity; joint axes and hierarchy;
facing and root path; action, reaction and transition timing; foot, hand, weapon
and environmental contact.

An external asset generator supplies geometry and appearance. Rigging supplies
the skeleton and skin, while animation or retargeting supplies motion. Register
the resulting files and their provenance separately. Code-authored proxies also
need correct facing, action timing and support; absence of another backend does
not remove these requirements.

For floating, disconnected or buried bodies inspect local joints, root
transforms and the support surface separately. Assign a clear owner to each
transform so pose and placement modules do not overwrite each other. Grounding
calculations must not accidentally feed back the prior frame's root offset.
Use the coordinate conventions of the selected rig, rather than imposing one
universal update order.

For sliding feet compare root displacement and planted phases. Select analytic
support trajectories, foot locking or IK as appropriate. Attach weapons to the
correct hand or wrist transform. Contact shadows support appearance but do not
prove geometric contact. Mark measured, interpolated and held actor tracks,
especially across overlap and occlusion; one merged mask is not two identities.

Inspect short bursts and neighboring frames for transitions, interpenetration
and reaction timing. Sample both active and recovery phases, then seek out of
order to verify that a later pose does not leak into an earlier time. Increasing
proxy detail alone does not establish source-matched shape or motion.
