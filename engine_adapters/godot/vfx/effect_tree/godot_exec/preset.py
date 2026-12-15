# -*- coding: utf-8 -*-
"""Executor switches, read from the environment with the same names as the UE executor.

The released videos were rendered with all of these off (the dataset presets); set a variable to 1 to turn one on.
  VFX_PARTICLE_LOOK   smoke / fire / explosion cards get per-card random rotation, size jitter and a life loop
  VFX_CARD_ENV_END    cards and baked-fluid meshes fade out at the end of a one-shot envelope
  VFX_NIAGARA         compact rising smoke / fire / explosion / spark cards are replaced by a look-alike of the
                      engine template systems (requires VFX_PARTICLE_LOOK)
  VFX_FRESNEL_MASK    the fresnel / wetness rim of meshes and strips is limited to the texture mask
  VFX_CUSTOM_MATERIAL custom materials (appearance.params.custom_material) on meshes, strips and billboards;
                      run_trees.py --preset extended sets it and also draws the draw: textures
  VFX_ASSET_SLOT      program cards (gen: assets, gen_cards.py); run_trees.py --preset extended sets it and runs their code
  VFX_AGENT_EXT       the tree extensions of the UE extended preset (VFX_AGENT_EXT .. EXT4 there): run_trees.py
                      --preset extended sets it and prepares the tree with ext.py
"""
import os


def _on(name):
    return os.environ.get(name, "0") == "1"


PARTICLE_LOOK = _on("VFX_PARTICLE_LOOK")
CARD_ENV_END = _on("VFX_CARD_ENV_END")
NIAGARA = _on("VFX_NIAGARA")
FRESNEL_MASK = _on("VFX_FRESNEL_MASK")
CUSTOM_MATERIAL = _on("VFX_CUSTOM_MATERIAL")
ASSET_SLOT = _on("VFX_ASSET_SLOT")
AGENT_EXT = _on("VFX_AGENT_EXT")
CONFORM = _on("VFX_CONFORM")      # UE samples the character mesh for relations.conforms; not implemented in Godot
