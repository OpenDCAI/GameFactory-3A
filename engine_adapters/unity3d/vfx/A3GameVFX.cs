using System;
using UnityEngine;
using Object = UnityEngine.Object;

namespace A3Game.EngineAdapters
{
    public static class A3GameVFX
    {
        // The prefab owns playback (e.g. ParticleSystem Play On Awake).
        // The helper owns the spawned instance, not the source prefab.
        public static GameObject SpawnPrefab(GameObject prefab, Vector3 position,
            Quaternion rotation, Transform parent = null, float lifetime = 0f)
        {
            if (!prefab) throw new ArgumentNullException(nameof(prefab));
            if (float.IsNaN(lifetime) || float.IsInfinity(lifetime) || lifetime < 0f)
                throw new ArgumentOutOfRangeException(nameof(lifetime));

            var instance = Object.Instantiate(prefab, position, rotation, parent);
            instance.SetActive(true);
            if (lifetime > 0f) Object.Destroy(instance, lifetime);
            return instance;
        }

        public static void Stop(GameObject instance)
        {
            if (!instance || !instance.scene.IsValid()) return;
            instance.SetActive(false);
            Object.Destroy(instance);
        }
    }
}
