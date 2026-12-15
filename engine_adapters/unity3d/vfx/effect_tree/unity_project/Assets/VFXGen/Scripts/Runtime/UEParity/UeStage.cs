using System.Collections.Generic;
using System.IO;
using System.Text;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Rendering.Universal;
using VFXGen.Modules;

namespace VFXGen.UEParity
{
    /// <summary>
    /// The UE ChoreoStage rebuilt from stage.json (floor, the ten kenney rocks with their exact
    /// transforms, the dusk sun), plus the parts that cannot be exported — sky atmosphere, sky light,
    /// height fog and UE's default post chain — approximated by constants in stage_calib.json that are
    /// fitted against UE frames. The camera is the CineCamera: 28 mm on a 24x24 mm back.
    /// </summary>
    public static class UeStage
    {
        public static Dictionary<string, object> Calib { get; private set; }
        /// <summary>Calibration: light the stage with this component only (null = everything).</summary>
        public static string StageComponent;

        static double C(string k, double def) => Py.F(Calib, k, def);
        static Color Lin(string k, Color def)
        {
            var v = Py.Vec(Py.Get(Calib, k));
            return v == null ? def : new Color((float)v[0], (float)v[1], (float)v[2]);
        }

        public static void LoadCalib(string exportRoot)
        {
            string p = Path.Combine(exportRoot, "stage_calib.json");
            Calib = File.Exists(p) ? TreeJson.ParseObject(File.ReadAllText(p, Encoding.UTF8)) : new Dictionary<string, object>();
        }

        public static Camera Build(UeAssets assets, CompiledTree ct, int res, out List<string> notes)
        {
            notes = new List<string>();
            LoadCalib(assets.exportRoot);
            var stage = TreeJson.ParseObject(File.ReadAllText(Path.Combine(assets.exportRoot, "stage.json"), Encoding.UTF8));
            var root = new GameObject("ue_stage").transform;
            Shader lit = Shader.Find("Universal Render Pipeline/Lit");
            var floorMat = new Material(lit) { name = "M_StageFloor" };
            floorMat.SetColor("_BaseColor", new Color(0.09f, 0.095f, 0.11f).gamma);
            floorMat.SetFloat("_Smoothness", (float)C("floor_smoothness", 0.25));
            floorMat.SetFloat("_Metallic", 0f);
            floorMat.SetFloat("_EnvironmentReflections", 0f);
            floorMat.EnableKeyword("_ENVIRONMENTREFLECTIONS_OFF");
            // calibration: render one lighting component alone (sun | amb_flat | amb_up | sky | none)
            string only = StageComponent;
            float On(string comp) => only == null || only == comp ? 1f : 0f;
            Light sun = null;
            foreach (var ao in Py.L(Py.Get(stage, "actors")))
            {
                var a = Py.D(ao);
                string cls = Py.S(a, "class");
                var loc = Py.Vec(Py.Get(a, "loc_cm")); var rr = Py.Vec(Py.Get(a, "rot_roll_pitch_yaw")); var sc = Py.Vec(Py.Get(a, "scale"));
                var rot = new Rot(rr[0], rr[1], rr[2]);
                if (cls == "StaticMeshActor")
                {
                    string mp = Py.S(a, "mesh") ?? "";
                    string name = mp.Contains("BasicShapes/Plane") ? "Plane" : Path.GetFileNameWithoutExtension(mp.Split('.')[0]);
                    var mesh = UeUnityAssets.Exported(assets, name);
                    if (mesh == null) { notes.Add("stage mesh missing " + name); continue; }
                    var go = new GameObject(Py.S(a, "label"));
                    go.transform.SetParent(root, false);
                    go.transform.position = UeUnityAssets.Pos(new V3(loc[0], loc[1], loc[2]));
                    go.transform.rotation = UeUnityAssets.Rotation(rot);
                    go.transform.localScale = UeUnityAssets.Scale(new V3(sc[0], sc[1], sc[2]));
                    go.AddComponent<MeshFilter>().sharedMesh = mesh;
                    var r = go.AddComponent<MeshRenderer>();
                    var mats = new Material[Mathf.Max(1, mesh.subMeshCount)];
                    for (int i = 0; i < mats.Length; i++) mats[i] = floorMat;
                    r.sharedMaterials = mats;
                    r.shadowCastingMode = name == "Plane" ? ShadowCastingMode.Off : ShadowCastingMode.On;
                    r.receiveShadows = true;
                }
                else if (cls == "DirectionalLight")
                {
                    var go = new GameObject("Sun_Dusk");
                    go.transform.SetParent(root, false);
                    go.transform.rotation = UeUnityAssets.Rotation(rot);
                    sun = go.AddComponent<Light>();
                    sun.type = LightType.Directional;
                    sun.color = Lin("sun_color", new Color(1.0f, 0.82f, 0.62f)).gamma;
                    sun.intensity = (float)C("sun_intensity", 5.0 / Mathf.PI) * On("sun");
                    sun.shadows = LightShadows.Soft;
                    sun.shadowStrength = (float)C("shadow_strength", 1.0);
                }
            }
            // sky light + atmosphere + height fog: fitted constants
            // UE SkyLight: an explicit ambient probe (flat + overhead lobe). Leaving it to Unity keeps the
            // default-skybox probe of a fresh scene, which washes lit props out in neutral grey.
            var sh = new SphericalHarmonicsL2();
            sh.Clear();
            sh.AddAmbientLight(Lin("amb_flat", new Color(0.03f, 0.035f, 0.05f)) * On("amb_flat"));
            sh.AddDirectionalLight(Vector3.up, Lin("amb_up", new Color(0.02f, 0.03f, 0.05f)) * On("amb_up"), 1f);
            RenderSettings.ambientMode = AmbientMode.Custom;
            RenderSettings.ambientProbe = sh;
            RenderSettings.fog = C("fog_density", 0.0) > 0;
            RenderSettings.fogMode = FogMode.ExponentialSquared;
            RenderSettings.fogDensity = (float)C("fog_density", 0.0);
            RenderSettings.fogColor = Lin("fog_color", new Color(0.3f, 0.35f, 0.45f)).gamma;
            RenderSettings.sun = sun;
            RenderSettings.skybox = SkyMaterial(sun);
            RenderSettings.skybox.SetFloat("_SkyScale", (float)C("sky_scale", 1.0) * On("sky"));
            // glossy lit surfaces (VAT goo) reflect this sky like UE's SkyLight specular
            Shader.SetGlobalTexture("_UeSkyTable", RenderSettings.skybox.GetTexture("_SkyTable"));
            Shader.SetGlobalFloat("_UeSkyScale", (float)C("sky_scale", 1.0) * On("sky"));
            RenderSettings.defaultReflectionMode = DefaultReflectionMode.Custom;
            RenderSettings.reflectionIntensity = (float)C("reflection_intensity", 0.3);
            Shader.SetGlobalVector("_UeLitSun", (Vector4)Lin("lit_sun", new Color(0.5f, 0.42f, 0.33f)) * On("sun"));
            Shader.SetGlobalVector("_UeLitAmbient", (Vector4)Lin("lit_ambient", new Color(0.2f, 0.22f, 0.28f)) * Mathf.Max(On("amb_flat"), On("amb_up")));
            UeSceneBuilder.PointLightPerCd = (float)C("point_per_cd", 1.0 / Mathf.PI) * (only == null ? 1f : 0f);
            UeUnityAssets.GrayLinear = Py.Truthy(Py.Get(Calib, "gray_linear"));
            Shader.SetGlobalFloat("_UeDebug", (float)C("debug_view", 0));
            Shader.SetGlobalFloat("_UeFresnelFlip", Py.Has(Calib, "fresnel_backface_flip") && !Py.Truthy(Py.Get(Calib, "fresnel_backface_flip")) ? 0f : 1f);
            if (Py.Truthy(Py.Get(Calib, "urp_post"))) BuildPost();

            // CineCamera: location / look-at from the compiler, 28 mm on 24 mm → vertical FOV 46.397°
            var camGo = new GameObject("CineCamera");
            var cam = camGo.AddComponent<Camera>();
            camGo.transform.position = UeUnityAssets.Pos(ct.camLoc);
            camGo.transform.rotation = UeUnityAssets.Rotation(ct.camRot);
            cam.fieldOfView = 2f * Mathf.Rad2Deg * Mathf.Atan(12f / 28f);
            cam.nearClipPlane = 0.1f;
            cam.farClipPlane = 2000f;
            cam.clearFlags = CameraClearFlags.Skybox;
            cam.allowHDR = true;
            cam.allowMSAA = true;
            var cd = cam.GetUniversalAdditionalCameraData();
            // UE's post chain runs in UePostChain on the linear HDR frame; URP post stays off
            cd.renderPostProcessing = Py.Truthy(Py.Get(Calib, "urp_post"));
            cd.antialiasing = AntialiasingMode.None;
            cd.renderShadows = true;
            return cam;
        }

        static Material SkyMaterial(Light sun)
        {
            var m = new Material(Shader.Find("VFXGen/UEParity/Sky")) { name = "ue_sky" };
            var table = Py.L(Py.Get(Calib, "sky_table"));
            const int N = 111;   // one texel per degree, -20..90
            var tex = new Texture2D(N, 1, TextureFormat.RGBAFloat, false, true) { wrapMode = TextureWrapMode.Clamp, filterMode = FilterMode.Bilinear };
            var px = new Color[N];
            for (int i = 0; i < N; i++)
            {
                double e = -20 + i;
                Color c = new Color(0.25f, 0.3f, 0.42f);
                if (table.Count > 0)
                {
                    // piecewise linear over [elev, r, g, b] rows sorted by elevation
                    var rows = new List<double[]>();
                    foreach (var r in table) { var l = Py.L(r); rows.Add(new[] { Py.F(l[0]), Py.F(l[1]), Py.F(l[2]), Py.F(l[3]) }); }
                    rows.Sort((x, y) => x[0].CompareTo(y[0]));
                    if (e <= rows[0][0]) c = new Color((float)rows[0][1], (float)rows[0][2], (float)rows[0][3]);
                    else if (e >= rows[rows.Count - 1][0]) { var r = rows[rows.Count - 1]; c = new Color((float)r[1], (float)r[2], (float)r[3]); }
                    else
                        for (int k = 0; k + 1 < rows.Count; k++)
                            if (e <= rows[k + 1][0])
                            {
                                double w = (e - rows[k][0]) / (rows[k + 1][0] - rows[k][0]);
                                c = new Color((float)(rows[k][1] + (rows[k + 1][1] - rows[k][1]) * w),
                                              (float)(rows[k][2] + (rows[k + 1][2] - rows[k][2]) * w),
                                              (float)(rows[k][3] + (rows[k + 1][3] - rows[k][3]) * w));
                                break;
                            }
                }
                px[i] = c;
            }
            tex.SetPixels(px);
            tex.Apply(false, false);
            m.SetTexture("_SkyTable", tex);
            if (sun != null) m.SetVector("_SunDir", -sun.transform.forward);
            var glow = Py.Vec(Py.Get(Calib, "sun_glow"));
            if (glow != null) m.SetVector("_SunGlow", new Vector4((float)glow[0], (float)glow[1], (float)glow[2], (float)C("sun_glow_exp", 8)));
            m.SetFloat("_SkyScale", (float)C("sky_scale", 1.0));
            return m;
        }

        /// <summary>UE default post chain: filmic (ACES-fitted) tonemapper, bloom, vignette, fixed exposure.</summary>
        static void BuildPost()
        {
            var go = new GameObject("ue_post");
            var vol = go.AddComponent<Volume>();
            vol.isGlobal = true;
            var p = ScriptableObject.CreateInstance<VolumeProfile>();
            var tm = p.Add<Tonemapping>(true); tm.mode.Override(TonemappingMode.ACES);
            var ca = p.Add<ColorAdjustments>(true);
            ca.postExposure.Override((float)C("post_exposure", -1.46));
            ca.saturation.Override((float)C("saturation", 0.0));
            ca.contrast.Override((float)C("contrast", 0.0));
            var bl = p.Add<Bloom>(true);
            bl.threshold.Override((float)C("bloom_threshold", 0.6));
            bl.intensity.Override((float)C("bloom_intensity", 0.6));
            bl.scatter.Override((float)C("bloom_scatter", 0.7));
            bl.highQualityFiltering.Override(true);
            var vg = p.Add<Vignette>(true);
            vg.intensity.Override((float)C("vignette_intensity", 0.3));
            vg.smoothness.Override((float)C("vignette_smoothness", 0.6));
            vol.profile = p;
        }
    }
}
