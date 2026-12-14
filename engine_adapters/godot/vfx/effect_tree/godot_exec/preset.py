# -*- coding: utf-8 -*-
"""Executor switches, read from the environment with the same names as the UE executor.

The released videos were rendered with all of these off (the dataset presets); set a variable to 1 to turn one on.
  VFX_PARTICLE_LOOK   smoke / fire / explosion cards get per-card random rotation, size jitter and a life loop
  VFX_CARD_ENV_END    cards and baked-fluid meshes fade out at the end of a one-shot envelope
  VFX_NIAGARA         compact rising smoke / fire / explosion / spark cards are replaced by a look-alike of the
                      engine template systems (requires VFX_PARTICLE_LOOK)
  VFX_FRESNEL_MASK    the fresnel / wetness rim of meshes and strips is limited to the texture mask
"""
import os


def _on(name):
    return os.environ.get(name, "0") == "1"


PARTICLE_LOOK = _on("VFX_PARTICLE_LOOK")
CARD_ENV_END = _on("VFX_CARD_ENV_END")
NIAGARA = _on("VFX_NIAGARA")
FRESNEL_MASK = _on("VFX_FRESNEL_MASK")
CONFORM = _on("VFX_CONFORM")      # UE samples the character mesh for relations.conforms; not implemented in Godot
