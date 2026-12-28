using System;
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.Rendering;

namespace A3Game.EngineAdapters
{
    public enum VFXStyle
    {
        Natural,
        Ink,
        Frost,
        Cyber
    }

    [Serializable]
    public sealed class SmokeOptions
    {
        public bool loop = true;
        public float duration = 5f;
        public float lifetime = 2.8f;
        public float emissionRate = 18f;
        public float riseSpeed = 0.8f;
        public float startSize = 0.55f;
        public float radius = 0.25f;
        public Color color = new Color(0.42f, 0.44f, 0.46f, 0.72f);
        public VFXStyle style = VFXStyle.Natural;
        public Texture2D particleTexture;
        public Material particleMaterial;
        public Vector2Int textureSheetTiles = Vector2Int.one;
        public bool forceAlphaBlend;
        /// <summary>World-space drift in m/s applied over the whole lifetime.</summary>
        public Vector3 wind = new Vector3(0.22f, 0f, 0.05f);
        /// <summary>Final puff size relative to the start size.</summary>
        public float growth = 2.6f;
    }

    [Serializable]
    public sealed class FireOptions
    {
        public bool loop = true;
        public float duration = 5f;
        public float lifetime = 1.15f;
        public float emissionRate = 42f;
        public float riseSpeed = 1.45f;
        public float startSize = 0.48f;
        public float radius = 0.2f;
        public float intensity = 1f;
        public VFXStyle style = VFXStyle.Natural;
        /// <summary>Ember density (0-1): embers per second = emissionRate * emberChance * 0.5. 0 disables.</summary>
        public float emberChance = 0.22f;
        /// <summary>Adds a soft additive glow at the base of the fire and on the ground below it.</summary>
        public bool baseGlow = true;
    }

    [Serializable]
    public sealed class BurstOptions
    {
        public int particleCount = 36;
        public float lifetime = 0.8f;
        public float speed = 3.2f;
        public float startSize = 0.3f;
        public float radius = 0.1f;
        /// <summary>Explosion only: spawn a shockwave ring and dust skirt on ground below.</summary>
        public bool groundEffects = true;
        /// <summary>Explosion only: max downward ray distance used to find the ground.</summary>
        public float groundProbeDistance = 3f;
        /// <summary>Dust/explosion smoke tint. Alpha controls density.</summary>
        public Color dustColor = new Color(0.6f, 0.49f, 0.36f, 0.8f);
    }

    /// <summary>
    /// Runtime VFX fallbacks that require no prefabs or third-party packages.
    /// Positions are Unity world-space meters. Call Stop for looping effects.
    /// Textures (soft dot, smoke puffs, flame tongues, ring) are generated in code.
    /// For correct blending in every render pipeline also copy
    /// A3Game_SoftParticle.shader; without it the code configures a built-in
    /// particle shader for transparent/additive blending.
    /// </summary>
    public static class A3GameVFX
    {
        static readonly Dictionary<string, Material> Materials = new Dictionary<string, Material>();
        static Texture2D softParticle;
        static Texture2D smokeSheet;
        static Texture2D flameSheet;
        static Texture2D ringTexture;
        static Texture2D emberTexture;

        public static GameObject SpawnPrefab(
            GameObject prefab,
            Vector3 position,
            Quaternion rotation,
            Vector3 scale,
            Transform parent = null)
        {
            if (prefab == null) throw new ArgumentNullException(nameof(prefab));
            var instance = UnityEngine.Object.Instantiate(prefab, position, rotation, parent);
            instance.name = "AAAGF_" + prefab.name;
            instance.transform.localScale = scale;
            foreach (var ps in instance.GetComponentsInChildren<ParticleSystem>())
                ps.Play(true);
            return instance;
        }

        // ------------------------------------------------------------------ Smoke

        public static GameObject SpawnSmoke(
            Vector3 position, SmokeOptions options = null, Transform parent = null)
        {
            options = options ?? new SmokeOptions();
            var root = CreateRoot("AAAGF_Smoke", position, parent);
            var ps = CreateSystem(root.transform, "smoke", false, GetSmokeSheet());
            var renderer = ps.GetComponent<ParticleSystemRenderer>();
            var customTexture = options.particleMaterial != null || options.particleTexture != null;
            if (options.particleMaterial != null)
            {
                renderer.sharedMaterial = options.forceAlphaBlend
                    ? CreateAlphaBlendedMaterial(options.particleMaterial)
                    : options.particleMaterial;
            }
            else if (options.particleTexture != null)
            {
                renderer.sharedMaterial = CreateMaterial(
                    false, options.particleTexture, "AAAGF_TexturedSmoke");
            }
            if (options.textureSheetTiles.x > 1 || options.textureSheetTiles.y > 1)
            {
                var sheet = ps.textureSheetAnimation;
                sheet.enabled = true;
                sheet.mode = ParticleSystemAnimationMode.Grid;
                sheet.animation = ParticleSystemAnimationType.WholeSheet;
                sheet.numTilesX = Mathf.Max(1, options.textureSheetTiles.x);
                sheet.numTilesY = Mathf.Max(1, options.textureSheetTiles.y);
                sheet.frameOverTime = new ParticleSystem.MinMaxCurve(
                    1f, AnimationCurve.Linear(0f, 0f, 1f, 1f));
                sheet.cycleCount = 1;
            }
            else if (!customTexture)
            {
                SetRandomTile(ps, 2, 2);
            }

            var main = ps.main;
            main.loop = options.loop;
            main.duration = Mathf.Max(0.05f, options.duration);
            main.startLifetime = new ParticleSystem.MinMaxCurve(
                options.lifetime * 0.8f, options.lifetime * 1.2f);
            main.startSpeed = new ParticleSystem.MinMaxCurve(
                options.riseSpeed * 0.55f, options.riseSpeed * 0.95f);
            main.startSize = new ParticleSystem.MinMaxCurve(
                options.startSize * 1.0f, options.startSize * 1.5f);
            main.startRotation = new ParticleSystem.MinMaxCurve(0f, Mathf.PI * 2f);
            main.simulationSpace = ParticleSystemSimulationSpace.World;

            var emission = ps.emission;
            emission.rateOverTime = options.emissionRate;
            var shape = ps.shape;
            shape.shapeType = ParticleSystemShapeType.Cone;
            shape.radius = options.radius;
            shape.angle = 14f;
            ps.transform.localRotation = Quaternion.Euler(-90f, 0f, 0f);
            // Keep newborn puffs out of the ground plane (avoids a hard slice line).
            ps.transform.localPosition = new Vector3(0f, options.startSize * 0.35f, 0f);

            // Puffs drift with the wind as they rise.
            SetWorldVelocity(ps, options.wind);

            var rotation = ps.rotationOverLifetime;
            rotation.enabled = true;
            rotation.z = new ParticleSystem.MinMaxCurve(-0.7f, 0.7f);

            var noise = ps.noise;
            noise.enabled = true;
            noise.strength = 0.35f;
            noise.frequency = 0.45f;
            noise.scrollSpeed = 0.15f;
            noise.octaveCount = 2;

            var growth = Mathf.Max(1f, options.growth);
            SetSizeCurve(ps, new AnimationCurve(
                new Keyframe(0f, 0.5f), new Keyframe(0.3f, 0.5f + (growth - 0.5f) * 0.45f),
                new Keyframe(1f, growth)));
            SetColorGradient(ps, SmokeGradient(options.color, options.style));
            AddStyleAccent(root.transform, options.style, options.loop, options.duration);
            PlayAndScheduleCleanup(root, ps, options.loop, options.duration, options.lifetime * 1.2f);
            return root;
        }

        // ------------------------------------------------------------------- Fire

        public static GameObject SpawnFire(
            Vector3 position, FireOptions options = null, Transform parent = null)
        {
            options = options ?? new FireOptions();
            var root = CreateRoot("AAAGF_Fire", position, parent);
            if (options.baseGlow) AddFireGlow(root.transform, options);
            var ps = CreateSystem(root.transform, "fire", true, GetFlameSheet());
            ConfigureFire(ps, options, options.loop, 0);
            AddFireCore(root.transform, options);
            AddEmbers(root.transform, options);
            AddStyleAccent(root.transform, options.style, options.loop, options.duration);
            PlayAndScheduleCleanup(root, ps, options.loop, options.duration, options.lifetime * 2.2f);
            return root;
        }

        // -------------------------------------------------------------- Explosion

        public static GameObject SpawnExplosion(
            Vector3 position, BurstOptions options = null, Transform parent = null)
        {
            options = options ?? new BurstOptions();
            var root = CreateRoot("AAAGF_Explosion", position, parent);
            var s = Mathf.Max(0.01f, options.startSize) / 0.3f; // scale vs. default size
            var life = Mathf.Max(0.05f, options.lifetime);
            var systems = new List<ParticleSystem>();

            // 1. Short, very bright flash.
            var flash = CreateSystem(root.transform, "flash", true, GetSoftParticle());
            ConfigureOneShot(flash, 1, 0f);
            var main = flash.main;
            main.startLifetime = Mathf.Min(0.16f, life * 0.2f);
            main.startSpeed = 0f;
            main.startSize = options.startSize * 8f;
            var flashShape = flash.shape;
            flashShape.enabled = false;
            SetSizeCurve(flash, new AnimationCurve(new Keyframe(0f, 0.45f), new Keyframe(1f, 1.15f)));
            SetColorGradient(flash, Grad(
                new[] { (0f, Color.white), (0.5f, new Color(1f, 0.9f, 0.6f)), (1f, new Color(1f, 0.6f, 0.2f)) },
                new[] { (0f, 1f), (0.35f, 0.85f), (1f, 0f) }));
            systems.Add(flash);

            // 2. Layered fireball: staggered puffs so it keeps boiling instead of
            //    popping as one uniform ball.
            var fireCount = Mathf.Clamp(Mathf.RoundToInt(options.particleCount * 0.5f), 6, 64);
            var stagger = new[] { 0f, life * 0.06f, life * 0.13f };
            var share = new[] { 0.5f, 0.3f, 0.2f };

            // 2a. Dark, alpha-blended rim behind the flames: gives the ball a
            //     silhouette and turns into soot as the fire burns out.
            var rim = CreateSystem(root.transform, "fireball_rim", false, GetSmokeSheet());
            ConfigureStaggered(rim, Mathf.Max(4, Mathf.RoundToInt(fireCount * 0.6f)), stagger, share);
            main = rim.main;
            main.startLifetime = new ParticleSystem.MinMaxCurve(life * 0.9f, life * 1.5f);
            main.startSpeed = new ParticleSystem.MinMaxCurve(options.speed * 0.4f, options.speed * 0.85f);
            main.startSize = new ParticleSystem.MinMaxCurve(options.startSize * 2.4f, options.startSize * 4f);
            main.startRotation = new ParticleSystem.MinMaxCurve(0f, Mathf.PI * 2f);
            main.gravityModifier = -0.12f;
            var shape = rim.shape;
            shape.shapeType = ParticleSystemShapeType.Sphere;
            shape.radius = Mathf.Max(0.03f, options.radius * 1.4f);
            var limit = rim.limitVelocityOverLifetime;
            limit.enabled = true;
            limit.limit = options.speed * 0.07f;
            limit.dampen = 0.2f;
            var rot = rim.rotationOverLifetime;
            rot.enabled = true;
            rot.z = new ParticleSystem.MinMaxCurve(-1f, 1f);
            SetRandomTile(rim, 2, 2);
            SetSizeCurve(rim, new AnimationCurve(
                new Keyframe(0f, 0.4f), new Keyframe(0.25f, 0.95f), new Keyframe(1f, 1.45f)));
            SetColorGradient(rim, Grad(
                new[]
                {
                    (0f, new Color(0.45f, 0.16f, 0.04f)), (0.3f, new Color(0.2f, 0.1f, 0.06f)),
                    (1f, new Color(0.17f, 0.15f, 0.14f))
                },
                new[] { (0f, 0f), (0.12f, 0.85f), (0.5f, 0.55f), (1f, 0f) }));
            SetSorting(rim, 2f);
            systems.Add(rim);

            // 2b. Orange body: noisy additive puffs, quickly cooling to red then nothing.
            var fireball = CreateSystem(root.transform, "fireball", true, GetSmokeSheet());
            ConfigureStaggered(fireball, fireCount, stagger, share);
            main = fireball.main;
            main.startLifetime = new ParticleSystem.MinMaxCurve(life * 0.45f, life * 0.9f);
            main.startSpeed = new ParticleSystem.MinMaxCurve(options.speed * 0.35f, options.speed * 0.8f);
            main.startSize = new ParticleSystem.MinMaxCurve(options.startSize * 1.6f, options.startSize * 3.8f);
            main.startRotation = new ParticleSystem.MinMaxCurve(0f, Mathf.PI * 2f);
            main.gravityModifier = -0.15f;
            shape = fireball.shape;
            shape.shapeType = ParticleSystemShapeType.Sphere;
            shape.radius = Mathf.Max(0.02f, options.radius);
            limit = fireball.limitVelocityOverLifetime;
            limit.enabled = true;
            limit.limit = options.speed * 0.08f;
            limit.dampen = 0.22f;
            rot = fireball.rotationOverLifetime;
            rot.enabled = true;
            rot.z = new ParticleSystem.MinMaxCurve(-2f, 2f);
            var fbNoise = fireball.noise;
            fbNoise.enabled = true;
            fbNoise.strength = 0.4f * s;
            fbNoise.frequency = 1.2f / s;
            fbNoise.scrollSpeed = 0.8f;
            SetRandomTile(fireball, 2, 2);
            SetSizeCurve(fireball, new AnimationCurve(
                new Keyframe(0f, 0.3f), new Keyframe(0.2f, 0.9f), new Keyframe(1f, 1.3f)));
            SetColorGradient(fireball, Grad(
                new[]
                {
                    (0f, new Color(1f, 0.85f, 0.5f)), (0.12f, new Color(1f, 0.55f, 0.12f)),
                    (0.35f, new Color(0.85f, 0.22f, 0.03f)), (0.6f, new Color(0.35f, 0.06f, 0.02f)),
                    (1f, new Color(0.05f, 0.01f, 0f))
                },
                new[] { (0f, 0.9f), (0.3f, 0.65f), (0.65f, 0.25f), (1f, 0f) }));
            systems.Add(fireball);

            // 2c. White-hot core: few small, bright puffs that die first.
            var core = CreateSystem(root.transform, "fireball_core", true, GetSmokeSheet());
            ConfigureStaggered(core, Mathf.Max(3, fireCount / 4), stagger, share);
            main = core.main;
            main.startLifetime = new ParticleSystem.MinMaxCurve(life * 0.22f, life * 0.4f);
            main.startSpeed = new ParticleSystem.MinMaxCurve(options.speed * 0.1f, options.speed * 0.3f);
            main.startSize = new ParticleSystem.MinMaxCurve(options.startSize * 1.4f, options.startSize * 2.4f);
            main.startRotation = new ParticleSystem.MinMaxCurve(0f, Mathf.PI * 2f);
            shape = core.shape;
            shape.shapeType = ParticleSystemShapeType.Sphere;
            shape.radius = Mathf.Max(0.02f, options.radius * 0.6f);
            rot = core.rotationOverLifetime;
            rot.enabled = true;
            rot.z = new ParticleSystem.MinMaxCurve(-3f, 3f);
            SetRandomTile(core, 2, 2);
            SetSizeCurve(core, new AnimationCurve(
                new Keyframe(0f, 0.5f), new Keyframe(0.3f, 1f), new Keyframe(1f, 0.8f)));
            SetColorGradient(core, Grad(
                new[] { (0f, Color.white), (0.4f, new Color(1f, 0.92f, 0.6f)), (1f, new Color(1f, 0.6f, 0.15f)) },
                new[] { (0f, 0.95f), (0.5f, 0.7f), (1f, 0f) }));
            SetSorting(core, -2f);
            systems.Add(core);

            // 3. Lingering smoke that takes over once the fireball fades.
            var smoke = CreateSystem(root.transform, "smoke", false, GetSmokeSheet());
            var smokeCount = Mathf.Clamp(Mathf.RoundToInt(options.particleCount * 0.4f), 6, 48);
            ConfigureOneShot(smoke, smokeCount, Mathf.Min(0.08f, life * 0.1f));
            main = smoke.main;
            main.startLifetime = new ParticleSystem.MinMaxCurve(life * 2.4f, life * 3.6f);
            main.startSpeed = new ParticleSystem.MinMaxCurve(options.speed * 0.2f, options.speed * 0.5f);
            main.startSize = new ParticleSystem.MinMaxCurve(options.startSize * 2.4f, options.startSize * 3.4f);
            main.startRotation = new ParticleSystem.MinMaxCurve(0f, Mathf.PI * 2f);
            main.gravityModifier = -0.06f;
            shape = smoke.shape;
            shape.shapeType = ParticleSystemShapeType.Sphere;
            shape.radius = Mathf.Max(0.05f, options.radius * 2f);
            limit = smoke.limitVelocityOverLifetime;
            limit.enabled = true;
            limit.limit = options.speed * 0.05f;
            limit.dampen = 0.15f;
            rot = smoke.rotationOverLifetime;
            rot.enabled = true;
            rot.z = new ParticleSystem.MinMaxCurve(-0.5f, 0.5f);
            var smokeNoise = smoke.noise;
            smokeNoise.enabled = true;
            smokeNoise.strength = 0.25f * s;
            smokeNoise.frequency = 0.5f / s;
            smokeNoise.scrollSpeed = 0.2f;
            SetRandomTile(smoke, 2, 2);
            SetSizeCurve(smoke, new AnimationCurve(
                new Keyframe(0f, 0.5f), new Keyframe(0.3f, 1f), new Keyframe(1f, 1.7f)));
            SetColorGradient(smoke, Grad(
                new[]
                {
                    (0f, new Color(0.32f, 0.2f, 0.12f)), (0.25f, new Color(0.24f, 0.22f, 0.21f)),
                    (1f, new Color(0.38f, 0.37f, 0.36f))
                },
                new[] { (0f, 0f), (0.12f, 0.9f), (0.55f, 0.6f), (1f, 0f) }));
            SetSorting(smoke, 3f);
            systems.Add(smoke);

            // 4. Radial sparks with short trails, pulled down by gravity.
            var sparks = CreateSystem(root.transform, "sparks", true, GetSoftParticle());
            ConfigureOneShot(sparks, Mathf.Clamp(options.particleCount, 4, 256), 0f);
            main = sparks.main;
            main.startLifetime = new ParticleSystem.MinMaxCurve(life * 0.45f, life * 1.1f);
            main.startSpeed = new ParticleSystem.MinMaxCurve(options.speed * 1.1f, options.speed * 2.4f);
            main.startSize = new ParticleSystem.MinMaxCurve(options.startSize * 0.1f, options.startSize * 0.2f);
            main.gravityModifier = 1.1f;
            shape = sparks.shape;
            shape.shapeType = ParticleSystemShapeType.Sphere;
            shape.radius = Mathf.Max(0.02f, options.radius);
            var drag = sparks.limitVelocityOverLifetime;
            drag.enabled = true;
            drag.limit = options.speed * 0.6f;
            drag.dampen = 0.06f;
            SetStretched(sparks, 0.035f, 1.2f);
            SetColorGradient(sparks, Grad(
                new[] { (0f, new Color(1f, 1f, 0.85f)), (0.35f, new Color(1f, 0.75f, 0.25f)), (1f, new Color(1f, 0.25f, 0.03f)) },
                new[] { (0f, 1f), (0.7f, 1f), (1f, 0f) }));
            SetSizeCurve(sparks, new AnimationCurve(new Keyframe(0f, 1f), new Keyframe(1f, 0.4f)));
            AddTrails(sparks, life * 0.18f);
            systems.Add(sparks);

            // 5. Ground shockwave ring and dust skirt (only if ground is found below).
            float maxLife = life * 3.6f;
#if A3GAME_VFX_PHYSICS
            if (options.groundEffects && Physics.Raycast(
                    position + Vector3.up * 0.05f, Vector3.down, out var hit,
                    Mathf.Max(0.1f, options.groundProbeDistance), ~0, QueryTriggerInteraction.Ignore))
            {
                var ground = new GameObject("ground");
                ground.transform.SetParent(root.transform, false);
                ground.transform.position = hit.point + hit.normal * 0.03f;

                var ring = CreateSystem(ground.transform, "shockwave", true, GetRingTexture());
                ConfigureOneShot(ring, 1, 0f);
                main = ring.main;
                main.startLifetime = Mathf.Clamp(life * 0.6f, 0.2f, 0.8f);
                main.startSpeed = 0f;
                main.startSize = options.startSize * 15f;
                var ringShape = ring.shape;
                ringShape.enabled = false;
                ring.GetComponent<ParticleSystemRenderer>().renderMode =
                    ParticleSystemRenderMode.HorizontalBillboard;
                SetSizeCurve(ring, new AnimationCurve(
                    new Keyframe(0f, 0.08f, 0f, 4f), new Keyframe(0.35f, 0.75f), new Keyframe(1f, 1f)));
                SetColorGradient(ring, Grad(
                    new[] { (0f, new Color(1f, 0.92f, 0.75f)), (1f, new Color(1f, 0.55f, 0.2f)) },
                    new[] { (0f, 0.95f), (0.4f, 0.6f), (1f, 0f) }));
                systems.Add(ring);

                var skirt = CreateSystem(ground.transform, "dust_skirt", false, GetSmokeSheet());
                ConfigureGroundDust(skirt, options, Mathf.Clamp(options.particleCount / 2, 8, 48),
                    options.speed * 0.9f, life * 2.2f, options.startSize * 2.2f);
                SetSorting(skirt, 4f);
                systems.Add(skirt);
            }
#endif

            foreach (var ps in systems) ps.Play();
            if (Application.isPlaying)
                UnityEngine.Object.Destroy(root, maxLife + 0.5f);
            return root;
        }

        // ------------------------------------------------------------------- Dust

        public static GameObject SpawnDust(
            Vector3 position, BurstOptions options = null, Transform parent = null)
        {
            options = options ?? new BurstOptions
            {
                particleCount = 26,
                lifetime = 1.6f,
                speed = 1.6f,
                startSize = 0.32f,
                radius = 0.25f
            };
            var root = CreateRoot("AAAGF_Dust", position, parent);
            var life = Mathf.Max(0.05f, options.lifetime);

            var ps = CreateSystem(root.transform, "dust", false, GetSmokeSheet());
            ConfigureGroundDust(ps, options, Mathf.Max(1, options.particleCount),
                options.speed, life, options.startSize);

            // A few clumps kicked upward that fall back down.
            var clumps = CreateSystem(root.transform, "dust_clumps", false, GetSmokeSheet());
            ConfigureOneShot(clumps, Mathf.Clamp(options.particleCount / 3, 3, 24), 0f);
            var main = clumps.main;
            main.startLifetime = new ParticleSystem.MinMaxCurve(life * 0.5f, life * 0.8f);
            main.startSpeed = new ParticleSystem.MinMaxCurve(options.speed * 0.9f, options.speed * 1.6f);
            main.startSize = new ParticleSystem.MinMaxCurve(options.startSize * 0.5f, options.startSize * 0.9f);
            main.startRotation = new ParticleSystem.MinMaxCurve(0f, Mathf.PI * 2f);
            main.gravityModifier = 0.7f;
            var shape = clumps.shape;
            shape.shapeType = ParticleSystemShapeType.Cone;
            shape.angle = 35f;
            shape.radius = Mathf.Max(0.02f, options.radius * 0.5f);
            clumps.transform.localRotation = Quaternion.Euler(-90f, 0f, 0f);
            SetRandomTile(clumps, 2, 2);
            SetSizeCurve(clumps, new AnimationCurve(new Keyframe(0f, 0.6f), new Keyframe(1f, 1.6f)));
            var c = options.dustColor;
            SetColorGradient(clumps, Grad(
                new[] { (0f, c * 0.8f), (1f, c) },
                new[] { (0f, 0f), (0.1f, Mathf.Clamp01(c.a * 1.05f)), (0.6f, c.a * 0.5f), (1f, 0f) }));
            SetSorting(clumps, -1f);

            ps.Play();
            clumps.Play();
            if (Application.isPlaying)
                UnityEngine.Object.Destroy(root, life * 1.35f + 0.3f);
            return root;
        }

        public static GameObject SpawnInkSmoke(Vector3 position, Transform parent = null)
        {
            return SpawnSmoke(position, new SmokeOptions
            {
                style = VFXStyle.Ink,
                color = new Color(0.08f, 0.09f, 0.1f, 0.9f),
                emissionRate = 23f,
                riseSpeed = 0.55f,
                startSize = 0.7f
            }, parent);
        }

        public static GameObject SpawnFrostFire(Vector3 position, Transform parent = null)
        {
            return SpawnFire(position, new FireOptions
            {
                style = VFXStyle.Frost,
                intensity = 0.9f,
                riseSpeed = 0.9f,
                emissionRate = 34f
            }, parent);
        }

        public static GameObject SpawnCyberFire(Vector3 position, Transform parent = null)
        {
            return SpawnFire(position, new FireOptions
            {
                style = VFXStyle.Cyber,
                intensity = 1.1f,
                lifetime = 0.75f,
                emissionRate = 48f
            }, parent);
        }

        public static void Stop(GameObject effectRoot, bool immediate = false)
        {
            if (effectRoot == null) return;
            var behavior = immediate
                ? ParticleSystemStopBehavior.StopEmittingAndClear
                : ParticleSystemStopBehavior.StopEmitting;
            foreach (var ps in effectRoot.GetComponentsInChildren<ParticleSystem>())
                ps.Stop(true, behavior);
            if (!immediate) return;
            if (Application.isPlaying) UnityEngine.Object.Destroy(effectRoot);
            else UnityEngine.Object.DestroyImmediate(effectRoot);
        }

        // ------------------------------------------------------------ Builders

        static GameObject CreateRoot(string name, Vector3 position, Transform parent)
        {
            var root = new GameObject(name);
            if (parent != null) root.transform.SetParent(parent, true);
            root.transform.position = position;
            return root;
        }

        static ParticleSystem CreateSystem(Transform parent, string name, bool additive)
        {
            return CreateSystem(parent, name, additive, GetSoftParticle());
        }

        static ParticleSystem CreateSystem(
            Transform parent, string name, bool additive, Texture2D texture)
        {
            var go = new GameObject(name);
            go.transform.SetParent(parent, false);
            var ps = go.AddComponent<ParticleSystem>();
            ps.Stop(true, ParticleSystemStopBehavior.StopEmittingAndClear);
            var main = ps.main;
            main.playOnAwake = false;
            main.maxParticles = 512;
            main.simulationSpace = ParticleSystemSimulationSpace.World;
            var renderer = go.GetComponent<ParticleSystemRenderer>();
            renderer.renderMode = ParticleSystemRenderMode.Billboard;
            renderer.sharedMaterial = GetMaterial(additive, texture);
            renderer.maxParticleSize = 4f;
            renderer.sortMode = additive ? ParticleSystemSortMode.None : ParticleSystemSortMode.Distance;
            renderer.shadowCastingMode = ShadowCastingMode.Off;
            renderer.receiveShadows = false;
            return ps;
        }

        static void ConfigureFire(ParticleSystem ps, FireOptions options, bool loop, int burstCount)
        {
            var main = ps.main;
            main.loop = loop;
            main.duration = Mathf.Max(0.05f, options.duration);
            main.startLifetime = new ParticleSystem.MinMaxCurve(
                options.lifetime * 0.6f, options.lifetime * 0.9f);
            main.startSpeed = new ParticleSystem.MinMaxCurve(
                options.riseSpeed * 0.55f, options.riseSpeed * 0.95f);
            main.startSize = new ParticleSystem.MinMaxCurve(
                options.startSize * 1.05f, options.startSize * 1.55f);
            main.startRotation = new ParticleSystem.MinMaxCurve(-0.15f, 0.15f);
            main.simulationSpace = ParticleSystemSimulationSpace.World;

            var emission = ps.emission;
            emission.rateOverTime = burstCount > 0 ? 0f : options.emissionRate;
            if (burstCount > 0)
                emission.SetBursts(new[] { MakeBurst(burstCount) });
            var shape = ps.shape;
            shape.shapeType = ParticleSystemShapeType.Cone;
            shape.radius = options.radius;
            shape.angle = 6f;
            ps.transform.localRotation = Quaternion.Euler(-90f, 0f, 0f);
            // Lift so the rounded base of the tongue texture sits on the ground
            // instead of being sliced off by it.
            ps.transform.localPosition = new Vector3(0f, options.startSize * 0.22f, 0f);

            // Pull tongues toward the axis so the flame narrows as it rises.
            var velocity = ps.velocityOverLifetime;
            velocity.enabled = true;
            velocity.space = ParticleSystemSimulationSpace.Local;
            velocity.radial = new ParticleSystem.MinMaxCurve(-options.radius * 1.6f);
            // Tongues slow down as they rise so the tips stay attached to the body.
            velocity.speedModifier = new ParticleSystem.MinMaxCurve(1f, new AnimationCurve(
                new Keyframe(0f, 1f), new Keyframe(0.5f, 0.72f), new Keyframe(1f, 0.5f)));

            var noise = ps.noise;
            noise.enabled = true;
            noise.separateAxes = true;
            noise.strengthX = 0.45f;
            noise.strengthY = 0.45f;
            noise.strengthZ = 0.1f;
            noise.frequency = 1.4f;
            noise.scrollSpeed = 1.3f;
            noise.octaveCount = 2;
            SetRandomTile(ps, 2, 2);
            // Wide at the base, steadily thinner towards the tip.
            SetSizeCurve(ps, new AnimationCurve(
                new Keyframe(0f, 0.65f), new Keyframe(0.12f, 1f),
                new Keyframe(0.5f, 0.72f), new Keyframe(1f, 0.12f)));
            SetColorGradient(ps, FireGradient(options.intensity, options.style));
        }

        /// <summary>Small, dense, bright licks hugging the ground: gives the fire a solid root.</summary>
        static void AddFireCore(Transform parent, FireOptions options)
        {
            var core = CreateSystem(parent, "fire_core", true, GetFlameSheet());
            var main = core.main;
            main.loop = options.loop;
            main.duration = Mathf.Max(0.05f, options.duration);
            main.startLifetime = new ParticleSystem.MinMaxCurve(
                options.lifetime * 0.3f, options.lifetime * 0.45f);
            main.startSpeed = new ParticleSystem.MinMaxCurve(
                options.riseSpeed * 0.25f, options.riseSpeed * 0.45f);
            main.startSize = new ParticleSystem.MinMaxCurve(
                options.startSize * 0.8f, options.startSize * 1.15f);
            main.startRotation = new ParticleSystem.MinMaxCurve(-0.1f, 0.1f);
            var emission = core.emission;
            emission.rateOverTime = options.emissionRate * 0.6f;
            var shape = core.shape;
            shape.shapeType = ParticleSystemShapeType.Cone;
            shape.radius = Mathf.Max(0.01f, options.radius * 0.75f);
            shape.angle = 4f;
            core.transform.localRotation = Quaternion.Euler(-90f, 0f, 0f);
            core.transform.localPosition = new Vector3(0f, options.startSize * 0.14f, 0f);
            var noise = core.noise;
            noise.enabled = true;
            noise.strength = 0.15f;
            noise.frequency = 2f;
            noise.scrollSpeed = 1.5f;
            SetRandomTile(core, 2, 2);
            SetSizeCurve(core, new AnimationCurve(
                new Keyframe(0f, 0.8f), new Keyframe(0.25f, 1f), new Keyframe(1f, 0.35f)));
            var p = FirePalette(options.style);
            var peak = Mathf.Clamp01(0.5f * Mathf.Max(0.1f, options.intensity));
            SetColorGradient(core, Grad(
                new[] { (0f, p[0]), (0.5f, Color.Lerp(p[0], p[1], 0.5f)), (1f, p[1]) },
                new[] { (0f, 0f), (0.12f, peak), (0.6f, peak * 0.7f), (1f, 0f) }));
            SetSorting(core, -1f);
        }

        static void AddFireGlow(Transform parent, FireOptions options)
        {
            var glow = CreateSystem(parent, "fire_glow", true, GetSoftParticle());
            glow.transform.localPosition = new Vector3(0f, options.startSize * 0.45f, 0f);
            var main = glow.main;
            main.loop = options.loop;
            main.duration = Mathf.Max(0.05f, options.duration);
            main.startLifetime = new ParticleSystem.MinMaxCurve(0.35f, 0.6f);
            main.startSpeed = new ParticleSystem.MinMaxCurve(0f, 0.15f);
            main.startSize = new ParticleSystem.MinMaxCurve(
                options.startSize * 2.4f, options.startSize * 3.2f);
            var emission = glow.emission;
            emission.rateOverTime = 9f;
            var shape = glow.shape;
            shape.shapeType = ParticleSystemShapeType.Sphere;
            shape.radius = options.radius * 0.5f;
            var palette = FirePalette(options.style);
            var glowAlpha = Mathf.Clamp01(0.16f * Mathf.Max(0.1f, options.intensity));
            SetColorGradient(glow, Grad(
                new[] { (0f, palette[2]), (1f, palette[2]) },
                new[] { (0f, 0f), (0.3f, glowAlpha), (1f, 0f) }));
            SetSorting(glow, 2f);

            // Warm light pool on the ground (horizontal billboard just above y=0).
            var pool = CreateSystem(parent, "fire_ground_glow", true, GetSoftParticle());
            pool.transform.localPosition = new Vector3(0f, 0.02f, 0f);
            pool.GetComponent<ParticleSystemRenderer>().renderMode =
                ParticleSystemRenderMode.HorizontalBillboard;
            main = pool.main;
            main.loop = options.loop;
            main.duration = Mathf.Max(0.05f, options.duration);
            main.startLifetime = new ParticleSystem.MinMaxCurve(0.5f, 0.8f);
            main.startSpeed = 0f;
            main.startSize = new ParticleSystem.MinMaxCurve(
                options.startSize * 3.4f + options.radius * 4f,
                options.startSize * 4f + options.radius * 4f);
            main.startRotation = new ParticleSystem.MinMaxCurve(0f, Mathf.PI * 2f);
            emission = pool.emission;
            emission.rateOverTime = 6f;
            var poolShape = pool.shape;
            poolShape.enabled = false;
            var poolAlpha = Mathf.Clamp01(0.22f * Mathf.Max(0.1f, options.intensity));
            SetColorGradient(pool, Grad(
                new[] { (0f, palette[1]), (1f, palette[2]) },
                new[] { (0f, 0f), (0.35f, poolAlpha), (1f, 0f) }));
            SetSorting(pool, 5f);
        }

        static void AddEmbers(Transform parent, FireOptions options)
        {
            if (options.emberChance <= 0f) return;
            var embers = CreateSystem(parent, "embers", true, GetEmberTexture());
            embers.transform.localPosition = new Vector3(0f, options.startSize * 0.6f, 0f);
            embers.transform.localRotation = Quaternion.Euler(-90f, 0f, 0f);
            var main = embers.main;
            main.loop = options.loop;
            main.duration = Mathf.Max(0.05f, options.duration);
            main.startLifetime = new ParticleSystem.MinMaxCurve(
                options.lifetime * 0.9f, options.lifetime * 1.7f);
            main.startSpeed = new ParticleSystem.MinMaxCurve(
                options.riseSpeed * 0.6f, options.riseSpeed * 1.3f);
            main.startSize = new ParticleSystem.MinMaxCurve(
                options.startSize * 0.13f, options.startSize * 0.22f);
            main.gravityModifier = -0.08f;
            var emission = embers.emission;
            emission.rateOverTime = Mathf.Max(
                1f, options.emissionRate * Mathf.Clamp01(options.emberChance) * 0.5f);
            // Occasional pops of several embers at once.
            emission.SetBursts(new[] { new ParticleSystem.Burst(0.4f, 2, 4, 0, 1.3f) });
            var shape = embers.shape;
            shape.shapeType = ParticleSystemShapeType.Cone;
            shape.angle = 22f;
            shape.radius = Mathf.Max(0.02f, options.radius * 0.8f);
            var limit = embers.limitVelocityOverLifetime;
            limit.enabled = true;
            limit.limit = Mathf.Max(0.1f, options.riseSpeed * 0.7f);
            limit.dampen = 0.08f;
            var noise = embers.noise;
            noise.enabled = true;
            noise.strength = 0.45f;
            noise.frequency = 1.1f;
            noise.scrollSpeed = 0.9f;
            noise.octaveCount = 2;
            var palette = FirePalette(options.style);
            SetColorGradient(embers, Grad(
                new[] { (0f, palette[0]), (0.25f, palette[1]), (1f, palette[2]) },
                new[] { (0f, 0f), (0.05f, 1f), (0.7f, 0.9f), (1f, 0f) }));
            SetSizeCurve(embers, new AnimationCurve(
                new Keyframe(0f, 1f), new Keyframe(0.6f, 0.8f), new Keyframe(1f, 0.25f)));
            AddTrails(embers, 0.16f, 0.01f, palette[2]);
            var trails = embers.trails;
            trails.ratio = 1f;
            trails.widthOverTrail = new ParticleSystem.MinMaxCurve(
                0.7f, new AnimationCurve(new Keyframe(0f, 1f), new Keyframe(1f, 0f)));
            SetSorting(embers, -2f);
        }

        static void ConfigureGroundDust(
            ParticleSystem ps, BurstOptions options, int count, float speed, float life, float size)
        {
            ConfigureOneShot(ps, count, 0f);
            var main = ps.main;
            main.startLifetime = new ParticleSystem.MinMaxCurve(life * 0.65f, life * 1.0f);
            main.startSpeed = new ParticleSystem.MinMaxCurve(speed * 0.6f, speed * 1.3f);
            main.startSize = new ParticleSystem.MinMaxCurve(size * 0.8f, size * 1.4f);
            main.startRotation = new ParticleSystem.MinMaxCurve(0f, Mathf.PI * 2f);
            main.gravityModifier = -0.03f;
            // Flat circle on the ground: particles roll outward and stay low.
            var shape = ps.shape;
            shape.shapeType = ParticleSystemShapeType.Circle;
            shape.radius = Mathf.Max(0.02f, options.radius);
            shape.radiusThickness = 1f;
            ps.transform.localRotation = Quaternion.Euler(-90f, 0f, 0f);
            ps.transform.localPosition = new Vector3(0f, size * 0.6f, 0f); // keep puffs out of the ground plane
            var limit = ps.limitVelocityOverLifetime;
            limit.enabled = true;
            limit.limit = speed * 0.12f;
            limit.dampen = 0.12f;
            SetWorldVelocity(ps, new Vector3(0f, 0.12f, 0f));
            var rot = ps.rotationOverLifetime;
            rot.enabled = true;
            rot.z = new ParticleSystem.MinMaxCurve(-0.8f, 0.8f);
            var noise = ps.noise;
            noise.enabled = true;
            noise.strength = 0.15f;
            noise.frequency = 0.8f;
            SetRandomTile(ps, 2, 2);
            SetSizeCurve(ps, new AnimationCurve(
                new Keyframe(0f, 0.45f), new Keyframe(0.25f, 1f), new Keyframe(1f, 1.8f)));
            var c = options.dustColor;
            var light = new Color(Mathf.Min(1f, c.r * 1.15f), Mathf.Min(1f, c.g * 1.15f), Mathf.Min(1f, c.b * 1.15f));
            SetColorGradient(ps, Grad(
                new[] { (0f, c * 0.85f), (0.4f, (Color)c), (1f, light) },
                new[] { (0f, 0f), (0.08f, c.a), (0.5f, c.a * 0.6f), (1f, 0f) }));
        }

        /// <summary>One-shot system whose particles are split over several delayed bursts.</summary>
        static void ConfigureStaggered(ParticleSystem ps, int count, float[] delays, float[] shares)
        {
            var main = ps.main;
            main.loop = false;
            main.duration = Mathf.Max(0.05f, delays[delays.Length - 1] + 0.05f);
            var emission = ps.emission;
            emission.rateOverTime = 0f;
            var bursts = new ParticleSystem.Burst[delays.Length];
            for (var i = 0; i < delays.Length; i++)
                bursts[i] = new ParticleSystem.Burst(
                    delays[i], (short)Mathf.Clamp(Mathf.RoundToInt(count * shares[i]), 1, short.MaxValue));
            emission.SetBursts(bursts);
        }

        static void ConfigureOneShot(ParticleSystem ps, int count, float delay)
        {
            var main = ps.main;
            main.loop = false;
            main.duration = Mathf.Max(0.05f, delay + 0.05f);
            var emission = ps.emission;
            emission.rateOverTime = 0f;
            emission.SetBursts(new[]
            {
                new ParticleSystem.Burst(delay, (short)Mathf.Clamp(count, 1, short.MaxValue))
            });
        }

        static void AddStyleAccent(
            Transform parent, VFXStyle style, bool loop, float duration)
        {
            if (style == VFXStyle.Natural) return;
            var ps = CreateSystem(parent, "style_accent", style != VFXStyle.Ink);
            var main = ps.main;
            main.loop = loop;
            main.duration = Mathf.Max(0.05f, duration);
            main.startLifetime = style == VFXStyle.Ink
                ? new ParticleSystem.MinMaxCurve(0.5f, 1.1f)
                : new ParticleSystem.MinMaxCurve(0.18f, 0.55f);
            main.startSpeed = style == VFXStyle.Ink
                ? new ParticleSystem.MinMaxCurve(0.15f, 0.5f)
                : new ParticleSystem.MinMaxCurve(0.7f, 1.8f);
            main.startSize = style == VFXStyle.Ink
                ? new ParticleSystem.MinMaxCurve(0.04f, 0.16f)
                : new ParticleSystem.MinMaxCurve(0.025f, 0.09f);
            main.simulationSpace = ParticleSystemSimulationSpace.World;
            var emission = ps.emission;
            emission.rateOverTime = style == VFXStyle.Cyber ? 18f : 9f;
            var shape = ps.shape;
            shape.shapeType = ParticleSystemShapeType.Sphere;
            shape.radius = 0.3f;
            var noise = ps.noise;
            noise.enabled = true;
            noise.frequency = style == VFXStyle.Cyber ? 4f : 1.2f;
            noise.strength = style == VFXStyle.Ink ? 0.25f : 0.55f;
            SetSizeCurve(ps, new AnimationCurve(
                new Keyframe(0f, 0.25f), new Keyframe(0.2f, 1f), new Keyframe(1f, 0f)));
            SetColorGradient(ps, AccentGradient(style));
            ps.Play();
        }

        static ParticleSystem.Burst MakeBurst(int count)
        {
            return new ParticleSystem.Burst(0f, (short)Mathf.Clamp(count, 1, short.MaxValue));
        }

        static void PlayAndScheduleCleanup(
            GameObject root, ParticleSystem ps, bool loop, float duration, float lifetime)
        {
            // Play every top-level system (glow, accents, main) with its children
            // (sub-emitters such as embers are driven by their parent).
            foreach (Transform child in root.transform)
            {
                var system = child.GetComponent<ParticleSystem>();
                if (system != null) system.Play(true);
            }
            if (!loop && Application.isPlaying)
                UnityEngine.Object.Destroy(root, Mathf.Max(0.05f, duration) + lifetime * 1.5f);
        }

        static void SetSizeCurve(ParticleSystem ps, AnimationCurve curve)
        {
            var size = ps.sizeOverLifetime;
            size.enabled = true;
            size.size = new ParticleSystem.MinMaxCurve(1f, curve);
        }

        static void SetColorGradient(ParticleSystem ps, Gradient gradient)
        {
            var color = ps.colorOverLifetime;
            color.enabled = true;
            color.color = new ParticleSystem.MinMaxGradient(gradient);
        }

        static void SetWorldVelocity(ParticleSystem ps, Vector3 velocity)
        {
            var vel = ps.velocityOverLifetime;
            vel.enabled = true;
            vel.space = ParticleSystemSimulationSpace.World;
            vel.x = new ParticleSystem.MinMaxCurve(velocity.x);
            vel.y = new ParticleSystem.MinMaxCurve(velocity.y);
            vel.z = new ParticleSystem.MinMaxCurve(velocity.z);
        }

        static void SetRandomTile(ParticleSystem ps, int tilesX, int tilesY)
        {
            var sheet = ps.textureSheetAnimation;
            sheet.enabled = true;
            sheet.mode = ParticleSystemAnimationMode.Grid;
            sheet.animation = ParticleSystemAnimationType.WholeSheet;
            sheet.numTilesX = tilesX;
            sheet.numTilesY = tilesY;
            // Constant random frame per particle (frameOverTime is normalized 0-1).
            sheet.frameOverTime = new ParticleSystem.MinMaxCurve(0f, 0.999f);
            sheet.cycleCount = 1;
        }

        static void SetStretched(ParticleSystem ps, float velocityScale, float lengthScale)
        {
            var renderer = ps.GetComponent<ParticleSystemRenderer>();
            renderer.renderMode = ParticleSystemRenderMode.Stretch;
            renderer.velocityScale = velocityScale;
            renderer.lengthScale = lengthScale;
        }

        static void SetSorting(ParticleSystem ps, float fudge)
        {
            // Higher fudge draws earlier (behind) relative to other systems.
            ps.GetComponent<ParticleSystemRenderer>().sortingFudge = fudge;
        }

        static void AddTrails(ParticleSystem ps, float trailLifetime)
        {
            AddTrails(ps, trailLifetime, 0.04f, new Color(1f, 0.5f, 0.15f));
        }

        static void AddTrails(
            ParticleSystem ps, float trailLifetime, float minVertexDistance, Color tailColor)
        {
            var trails = ps.trails;
            trails.enabled = true;
            trails.ratio = 0.7f;
            trails.lifetime = new ParticleSystem.MinMaxCurve(Mathf.Max(0.02f, trailLifetime));
            trails.minVertexDistance = minVertexDistance;
            trails.dieWithParticles = true;
            trails.inheritParticleColor = true;
            trails.sizeAffectsWidth = true;
            trails.widthOverTrail = new ParticleSystem.MinMaxCurve(
                0.6f, new AnimationCurve(new Keyframe(0f, 1f), new Keyframe(1f, 0f)));
            trails.colorOverTrail = new ParticleSystem.MinMaxGradient(Grad(
                new[] { (0f, Color.white), (1f, tailColor) },
                new[] { (0f, 1f), (1f, 0f) }));
            ps.GetComponent<ParticleSystemRenderer>().trailMaterial =
                GetMaterial(true, GetSoftParticle());
        }

        // ------------------------------------------------------------ Gradients

        static Gradient Grad((float t, Color c)[] colors, (float t, float a)[] alphas)
        {
            var gradient = new Gradient();
            var ck = new GradientColorKey[colors.Length];
            for (var i = 0; i < colors.Length; i++)
                ck[i] = new GradientColorKey(colors[i].c, colors[i].t);
            var ak = new GradientAlphaKey[alphas.Length];
            for (var i = 0; i < alphas.Length; i++)
                ak[i] = new GradientAlphaKey(alphas[i].a, alphas[i].t);
            gradient.SetKeys(ck, ak);
            return gradient;
        }

        /// <summary>core, primary, secondary, tail</summary>
        static Color[] FirePalette(VFXStyle style)
        {
            switch (style)
            {
                case VFXStyle.Ink:
                    return new[]
                    {
                        new Color(0.9f, 0.92f, 0.9f), new Color(0.32f, 0.34f, 0.33f),
                        new Color(0.08f, 0.09f, 0.09f), Color.black
                    };
                case VFXStyle.Frost:
                    return new[]
                    {
                        new Color(0.95f, 1f, 1f), new Color(0.35f, 0.9f, 1f),
                        new Color(0.12f, 0.38f, 1f), new Color(0.03f, 0.08f, 0.25f)
                    };
                case VFXStyle.Cyber:
                    return new[]
                    {
                        new Color(0.82f, 1f, 1f), new Color(0.05f, 0.95f, 1f),
                        new Color(1f, 0.05f, 0.72f), new Color(0.18f, 0.01f, 0.28f)
                    };
                default:
                    return new[]
                    {
                        new Color(1f, 0.98f, 0.88f), new Color(1f, 0.72f, 0.18f),
                        new Color(1f, 0.28f, 0.03f), new Color(0.35f, 0.03f, 0f)
                    };
            }
        }

        static Gradient FireGradient(float intensity, VFXStyle style)
        {
            intensity = Mathf.Max(0.1f, intensity);
            var p = FirePalette(style);
            var peak = Mathf.Clamp01(0.55f * intensity);
            return Grad(
                new[]
                {
                    (0f, p[0]), (0.12f, Color.Lerp(p[0], p[1], 0.65f)), (0.3f, p[1]),
                    (0.58f, p[2]), (1f, p[3])
                },
                // Fade starts early so the upper tips dissolve instead of floating.
                new[] { (0f, 0f), (0.06f, peak), (0.32f, peak * 0.9f), (0.68f, peak * 0.4f), (1f, 0f) });
        }

        static Gradient SmokeGradient(Color color, VFXStyle style)
        {
            if (style == VFXStyle.Ink) color = new Color(0.06f, 0.07f, 0.075f, 0.9f);
            else if (style == VFXStyle.Frost) color = new Color(0.52f, 0.82f, 0.9f, 0.6f);
            else if (style == VFXStyle.Cyber) color = new Color(0.15f, 0.75f, 0.9f, 0.58f);
            var dark = new Color(color.r * 0.7f, color.g * 0.7f, color.b * 0.7f);
            var light = new Color(
                Mathf.Min(1f, color.r * 1.2f + 0.05f), Mathf.Min(1f, color.g * 1.2f + 0.05f),
                Mathf.Min(1f, color.b * 1.2f + 0.05f));
            return Grad(
                new[] { (0f, dark), (0.35f, new Color(color.r, color.g, color.b)), (1f, light) },
                new[] { (0f, 0f), (0.06f, color.a), (0.5f, color.a * 0.75f), (1f, 0f) });
        }

        static Gradient AccentGradient(VFXStyle style)
        {
            var gradient = new Gradient();
            var primary = style == VFXStyle.Ink
                ? new Color(0.02f, 0.025f, 0.03f)
                : style == VFXStyle.Frost
                    ? new Color(0.72f, 0.96f, 1f)
                    : new Color(0.05f, 1f, 0.95f);
            var secondary = style == VFXStyle.Cyber
                ? new Color(1f, 0.04f, 0.72f)
                : Color.white;
            gradient.SetKeys(
                new[]
                {
                    new GradientColorKey(primary, 0f),
                    new GradientColorKey(secondary, 0.65f),
                    new GradientColorKey(primary, 1f)
                },
                new[]
                {
                    new GradientAlphaKey(0f, 0f),
                    new GradientAlphaKey(1f, 0.15f),
                    new GradientAlphaKey(0f, 1f)
                });
            return gradient;
        }

        // ------------------------------------------------------------ Materials

        static Material GetMaterial(bool additive)
        {
            return GetMaterial(additive, GetSoftParticle());
        }

        static Material GetMaterial(bool additive, Texture2D texture)
        {
            var key = (additive ? "add_" : "alpha_") + texture.name;
            if (Materials.TryGetValue(key, out var cached) && cached != null)
                return cached;
            var material = CreateMaterial(
                additive, texture, (additive ? "AAAGF_Additive_" : "AAAGF_Alpha_") + texture.name);
            material.hideFlags = HideFlags.DontSave;
            Materials[key] = material;
            return material;
        }

        static Shader FindParticleShader(bool additive)
        {
            var shader = Shader.Find("A3Game/SoftParticle");
            if (shader != null) return shader;
            if (GraphicsSettings.currentRenderPipeline != null)
            {
                shader = Shader.Find("Universal Render Pipeline/Particles/Unlit");
                if (shader != null) return shader;
            }
            return Shader.Find("Particles/Standard Unlit")
                   ?? Shader.Find(additive
                       ? "Legacy Shaders/Particles/Additive"
                       : "Legacy Shaders/Particles/Alpha Blended")
                   ?? Shader.Find(additive ? "Mobile/Particles/Additive" : "Mobile/Particles/Alpha Blended")
                   ?? Shader.Find("Sprites/Default");
        }

        static Material CreateMaterial(bool additive, Texture texture, string name)
        {
            var shader = FindParticleShader(additive);
            if (shader == null)
                throw new InvalidOperationException("No compatible particle shader is available");

            var material = new Material(shader) { name = name };
            if (material.HasProperty("_MainTex")) material.mainTexture = texture;
            if (material.HasProperty("_BaseMap")) material.SetTexture("_BaseMap", texture);
            if (material.HasProperty("_BaseColor")) material.SetColor("_BaseColor", Color.white);
            if (material.HasProperty("_Color")) material.SetColor("_Color", Color.white);
            if (material.HasProperty("_TintColor"))
                material.SetColor("_TintColor", new Color(0.5f, 0.5f, 0.5f, 0.5f));

            var src = (int)BlendMode.SrcAlpha;
            var dst = (int)(additive ? BlendMode.One : BlendMode.OneMinusSrcAlpha);

            if (material.HasProperty("_Surface"))
            {
                // URP Particles/Unlit (and similar SRP surface shaders).
                material.SetFloat("_Surface", 1f);
                material.SetFloat("_Blend", additive ? 2f : 0f);
                material.EnableKeyword("_SURFACE_TYPE_TRANSPARENT");
                material.DisableKeyword("_ALPHAPREMULTIPLY_ON");
                material.DisableKeyword("_ALPHAMODULATE_ON");
            }
            else if (material.HasProperty("_Mode"))
            {
                // Built-in Particles/Standard Unlit: its ShaderGUI normally applies
                // these when _Mode changes, which never runs for code-made materials.
                material.SetFloat("_Mode", additive ? 4f : 2f); // Additive / Fade
                material.SetFloat("_ColorMode", 0f); // Multiply
                material.DisableKeyword("_ALPHATEST_ON");
                material.EnableKeyword("_ALPHABLEND_ON");
                material.DisableKeyword("_ALPHAPREMULTIPLY_ON");
                material.DisableKeyword("_ALPHAMODULATE_ON");
                material.DisableKeyword("_COLOROVERLAY_ON");
                material.DisableKeyword("_COLORCOLOR_ON");
                material.DisableKeyword("_COLORADDSUBDIFF_ON");
                if (material.HasProperty("_BlendOp")) material.SetFloat("_BlendOp", (float)BlendOp.Add);
                if (material.HasProperty("_Cull")) material.SetFloat("_Cull", (float)CullMode.Off);
            }

            if (material.HasProperty("_SrcBlend")) material.SetFloat("_SrcBlend", src);
            if (material.HasProperty("_DstBlend")) material.SetFloat("_DstBlend", dst);
            if (material.HasProperty("_SrcBlendAlpha")) material.SetFloat("_SrcBlendAlpha", (float)BlendMode.One);
            if (material.HasProperty("_DstBlendAlpha"))
                material.SetFloat("_DstBlendAlpha", (float)(additive ? BlendMode.One : BlendMode.OneMinusSrcAlpha));
            if (material.HasProperty("_ZWrite")) material.SetFloat("_ZWrite", 0f);
            material.SetOverrideTag("RenderType", "Transparent");
            material.renderQueue = (int)RenderQueue.Transparent;
            return material;
        }

        static Material CreateAlphaBlendedMaterial(Material source)
        {
            var material = new Material(source)
            {
                name = source.name + "_AAAGF_AlphaBlend"
            };
            material.DisableKeyword("_ALPHAPREMULTIPLY_ON");
            material.EnableKeyword("_ALPHABLEND_ON");
            material.EnableKeyword("_SURFACE_TYPE_TRANSPARENT");
            if (material.HasProperty("_Surface")) material.SetFloat("_Surface", 1f);
            if (material.HasProperty("_Blend")) material.SetFloat("_Blend", 0f);
            if (material.HasProperty("_SrcBlend"))
                material.SetInt("_SrcBlend", (int)BlendMode.SrcAlpha);
            if (material.HasProperty("_DstBlend"))
                material.SetInt("_DstBlend", (int)BlendMode.OneMinusSrcAlpha);
            if (material.HasProperty("_SrcBlendAlpha"))
                material.SetInt("_SrcBlendAlpha", (int)BlendMode.One);
            if (material.HasProperty("_DstBlendAlpha"))
                material.SetInt("_DstBlendAlpha", (int)BlendMode.OneMinusSrcAlpha);
            if (material.HasProperty("_ZWrite")) material.SetInt("_ZWrite", 0);
            material.SetOverrideTag("RenderType", "Transparent");
            material.renderQueue = 3000;
            return material;
        }

        // ------------------------------------------------------------- Textures

        static Texture2D NewTexture(string name, int size)
        {
            return new Texture2D(size, size, TextureFormat.RGBA32, true)
            {
                name = name,
                filterMode = FilterMode.Bilinear,
                wrapMode = TextureWrapMode.Clamp,
                hideFlags = HideFlags.DontSave
            };
        }

        static Texture2D GetSoftParticle()
        {
            if (softParticle != null) return softParticle;
            const int size = 64;
            softParticle = NewTexture("AAAGF_SoftParticle", size);
            var pixels = new Color[size * size];
            for (var y = 0; y < size; y++)
            for (var x = 0; x < size; x++)
            {
                var dx = (x + 0.5f) / size * 2f - 1f;
                var dy = (y + 0.5f) / size * 2f - 1f;
                var alpha = Mathf.Clamp01(1f - Mathf.Sqrt(dx * dx + dy * dy));
                alpha = alpha * alpha * (3f - 2f * alpha);
                pixels[y * size + x] = new Color(1f, 1f, 1f, alpha);
            }
            softParticle.SetPixels(pixels);
            softParticle.Apply(true, true);
            return softParticle;
        }

        /// <summary>2x2 sheet of billowy noise puffs (smoke, dust, fireball).</summary>
        static Texture2D GetSmokeSheet()
        {
            if (smokeSheet != null) return smokeSheet;
            const int tile = 128, size = tile * 2;
            smokeSheet = NewTexture("AAAGF_SmokeSheet", size);
            var pixels = new Color[size * size];
            for (var t = 0; t < 4; t++)
            {
                var ox = (t % 2) * tile;
                var oy = (t / 2) * tile;
                var seed = 11 + t * 37;
                for (var y = 0; y < tile; y++)
                for (var x = 0; x < tile; x++)
                {
                    var u = (x + 0.5f) / tile * 2f - 1f;
                    var v = (y + 0.5f) / tile * 2f - 1f;
                    var r = Mathf.Sqrt(u * u + v * v);
                    var n = Fbm(u * 2.4f + 5f, v * 2.4f + 5f, seed, 5);
                    var detail = Fbm(u * 6f + 9f, v * 6f + 9f, seed + 3, 3);
                    var warped = r + (n - 0.5f) * 0.7f;
                    var body = Smooth(Mathf.Clamp01((1f - warped) * 1.6f));
                    var alpha = body * (0.55f + 0.65f * detail);
                    alpha *= Mathf.Clamp01((1f - r) * 4f); // guarantee clean tile edge
                    alpha = Mathf.Clamp01(alpha);
                    // Fake top light: brighter upper-left, darker underside.
                    var shade = Mathf.Clamp01(0.72f + 0.22f * (v - u * 0.3f) * 0.5f + 0.25f * (detail - 0.5f) + 0.1f);
                    pixels[(oy + y) * size + ox + x] = new Color(shade, shade, shade, alpha);
                }
            }
            smokeSheet.SetPixels(pixels);
            smokeSheet.Apply(true, true);
            return smokeSheet;
        }

        /// <summary>2x2 sheet of flame tongues: round base tapering to a wavy tip.</summary>
        static Texture2D GetFlameSheet()
        {
            if (flameSheet != null) return flameSheet;
            const int tile = 128, size = tile * 2;
            flameSheet = NewTexture("AAAGF_FlameSheet", size);
            var pixels = new Color[size * size];
            for (var t = 0; t < 4; t++)
            {
                var ox = (t % 2) * tile;
                var oy = (t / 2) * tile;
                var seed = 101 + t * 53;
                for (var y = 0; y < tile; y++)
                for (var x = 0; x < tile; x++)
                {
                    var u = (x + 0.5f) / tile * 2f - 1f; // -1..1
                    var v = (y + 0.5f) / tile;           // 0 bottom .. 1 top
                    var n = Fbm(u * 1.8f + t * 3.1f, v * 3.2f, seed, 4);
                    var uu = u + (n - 0.5f) * 0.9f * v + Mathf.Sin(v * 7f + t) * 0.06f * v;
                    var b = Mathf.Clamp01(v / 0.28f);
                    var bottom = Mathf.Sqrt(Mathf.Max(0f, 1f - (1f - b) * (1f - b)));
                    var top = Mathf.Pow(Mathf.Clamp01((1f - v) / 0.72f), 1.1f);
                    var width = 0.7f * bottom * top * (0.85f + 0.3f * n);
                    var d = Mathf.Abs(uu) / Mathf.Max(width, 1e-4f);
                    var alpha = Smooth(Mathf.Clamp01((1f - d) * 1.8f));
                    alpha *= 0.7f + 0.3f * Fbm(u * 5f, v * 8f, seed + 7, 2);
                    alpha *= Mathf.Clamp01((1f - Mathf.Abs(u)) * 6f) * Mathf.Clamp01(v * 20f)
                             * Mathf.Clamp01((1f - v) * 12f);
                    pixels[(oy + y) * size + ox + x] = new Color(1f, 1f, 1f, Mathf.Clamp01(alpha));
                }
            }
            flameSheet.SetPixels(pixels);
            flameSheet.Apply(true, true);
            return flameSheet;
        }

        /// <summary>Hot point with a tight bright core and short halo (embers).</summary>
        static Texture2D GetEmberTexture()
        {
            if (emberTexture != null) return emberTexture;
            const int size = 32;
            emberTexture = NewTexture("AAAGF_Ember", size);
            var pixels = new Color[size * size];
            for (var y = 0; y < size; y++)
            for (var x = 0; x < size; x++)
            {
                var dx = (x + 0.5f) / size * 2f - 1f;
                var dy = (y + 0.5f) / size * 2f - 1f;
                var r = Mathf.Sqrt(dx * dx + dy * dy);
                var core = Smooth(Mathf.Clamp01((0.55f - r) / 0.25f));
                var halo = Mathf.Clamp01(1f - r) * 0.6f;
                pixels[y * size + x] = new Color(1f, 1f, 1f, Mathf.Clamp01(core + halo * halo));
            }
            emberTexture.SetPixels(pixels);
            emberTexture.Apply(true, true);
            return emberTexture;
        }

        static Texture2D GetRingTexture()
        {
            if (ringTexture != null) return ringTexture;
            const int size = 128;
            ringTexture = NewTexture("AAAGF_Ring", size);
            var pixels = new Color[size * size];
            for (var y = 0; y < size; y++)
            for (var x = 0; x < size; x++)
            {
                var u = (x + 0.5f) / size * 2f - 1f;
                var v = (y + 0.5f) / size * 2f - 1f;
                var r = Mathf.Sqrt(u * u + v * v);
                var ring = Mathf.Exp(-Mathf.Pow((r - 0.8f) / 0.07f, 2f));
                var inner = 0.22f * Mathf.Exp(-Mathf.Pow((r - 0.62f) / 0.18f, 2f));
                var alpha = Mathf.Clamp01((ring + inner) * Mathf.Clamp01((1f - r) * 10f));
                pixels[y * size + x] = new Color(1f, 1f, 1f, alpha);
            }
            ringTexture.SetPixels(pixels);
            ringTexture.Apply(true, true);
            return ringTexture;
        }

        static float Smooth(float x) => x * x * (3f - 2f * x);

        static float Hash(int x, int y, int seed)
        {
            unchecked
            {
                var h = x * 374761393 + y * 668265263 + seed * 1442695041;
                h = (h ^ (h >> 13)) * 1274126177;
                h ^= h >> 16;
                return (h & 0x7fffffff) / (float)int.MaxValue;
            }
        }

        static float ValueNoise(float x, float y, int seed)
        {
            var xi = Mathf.FloorToInt(x);
            var yi = Mathf.FloorToInt(y);
            var xf = Smooth(x - xi);
            var yf = Smooth(y - yi);
            var a = Mathf.Lerp(Hash(xi, yi, seed), Hash(xi + 1, yi, seed), xf);
            var b = Mathf.Lerp(Hash(xi, yi + 1, seed), Hash(xi + 1, yi + 1, seed), xf);
            return Mathf.Lerp(a, b, yf);
        }

        static float Fbm(float x, float y, int seed, int octaves)
        {
            float sum = 0f, amp = 0.5f, norm = 0f;
            for (var i = 0; i < octaves; i++)
            {
                sum += ValueNoise(x, y, seed + i * 17) * amp;
                norm += amp;
                x *= 2.03f;
                y *= 2.03f;
                amp *= 0.5f;
            }
            return sum / norm;
        }
    }
}
