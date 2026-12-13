using System;
using UnityEngine;
using UnityEngine.VFX;
using Object = UnityEngine.Object;

namespace A3Game.EngineAdapters
{
    public static class A3GameVFXGraph
    {
        public static VisualEffect Spawn(VisualEffect prefab, Vector3 position,
            Quaternion rotation, Transform parent = null, float lifetime = 0f)
        {
            if (!prefab || !prefab.visualEffectAsset)
                throw new ArgumentException("Provide a VisualEffect prefab with a graph asset assigned", nameof(prefab));
            if (float.IsNaN(lifetime) || float.IsInfinity(lifetime) || lifetime < 0f)
                throw new ArgumentOutOfRangeException(nameof(lifetime));

            var effect = Object.Instantiate(prefab, position, rotation, parent);
            effect.gameObject.SetActive(true); // The graph receives its configured initial event.
            if (lifetime > 0f) Object.Destroy(effect.gameObject, lifetime);
            return effect;
        }

        public static void Stop(VisualEffect effect, bool destroy = false)
        {
            if (!effect || !effect.gameObject.scene.IsValid()) return;
            effect.Stop();
            if (!destroy) return;
            effect.gameObject.SetActive(false);
            Object.Destroy(effect.gameObject);
        }
    }
}
