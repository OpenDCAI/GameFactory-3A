using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Rendering.Universal;
using VFXGen.Modules;
using VFXGen.UEParity;

namespace VFXGen.EditorTools
{
    /// <summary>
    /// Renders schema 4.x trees with the UE-parity executor (port of executor_ue/engine/ue_render/tree_compile_b.py) on the
    /// UE ChoreoStage replica, frame-for-frame comparable with the dataset videos rendered in UE.
    ///   Tuanjie -batchmode -projectPath P -executeMethod VFXGen.EditorTools.UeParityRenderer.RenderCli
    ///     -trees DIR|FILE [-ids a,b] -outDir DIR -repo DATA_ROOT -export EXPORT_DIR
    ///     [-reports compiled_dir] [-res 768] [-frames 90] [-only 0,45,89] [-stageSpec DIR] -quit
    /// DATA_ROOT: the folder that holds data/ (executor_ue); EXPORT_DIR: the UE stage export (executor_unity/export).
    /// -stageSpec: optional bench stage / screen layer per tree (DIR/&lt;id&gt;.stage.json, see ParityStage); absent = unchanged.
    /// Output per tree: %04d.png + meta.json (compile record, Unity warnings, actor count).
    /// </summary>
    public static class UeParityRenderer
    {
        public static void RenderCli()
        {
            int code = 0;
            try
            {
                string trees = Arg("-trees"), outDir = Arg("-outDir"), repo = Arg("-repo"), export = Arg("-export");
                string reports = Arg("-reports") ?? (repo != null ? Path.Combine(repo, "data", "gt", "d0", "compiled") : null);
                int res = int.TryParse(Arg("-res"), out var r) ? r : 768;
                int frames = int.TryParse(Arg("-frames"), out var f) ? f : UeCompiler.N_FRAMES;
                var only = (Arg("-only") ?? "").Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries).Select(int.Parse).ToList();
                var ids = (Arg("-ids") ?? "").Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries).ToList();
                if (trees == null || outDir == null || repo == null || export == null)
                    throw new ArgumentException("-trees -outDir -repo -export are required");
                if (GraphicsSettings.currentRenderPipeline == null)
                    throw new InvalidOperationException("URP is not active in this project (Graphics Settings has no pipeline asset)");
                // Async shader compilation draws nothing with a variant's first use: the first tree of
                // every batch came out with missing meshes. Compile synchronously.
                EditorSettings.asyncShaderCompilation = false;
                ShaderUtil.allowAsyncCompilation = false;
                PreparePipeline();
                var files = Directory.Exists(trees) ? Directory.GetFiles(trees, "*.json").OrderBy(x => x, StringComparer.Ordinal).ToList()
                                                    : new List<string> { trees };
                if (ids.Count > 0) files = files.Where(p => ids.Contains(Path.GetFileNameWithoutExtension(p))).ToList();
                var failed = new List<string>();
                foreach (var file in files)
                {
                    try { RenderOne(file, outDir, repo, export, reports, res, frames, only); }
                    catch (Exception e)
                    {
                        failed.Add(Path.GetFileNameWithoutExtension(file) + ": " + e.Message);
                        Debug.LogError("[UEParity] FAIL " + Path.GetFileName(file) + ": " + e);
                    }
                }
                Debug.Log($"[UEParity] DONE trees={files.Count} failed={failed.Count}");
                if (failed.Count > 0) { Debug.LogError("[UEParity] failed: " + string.Join(" | ", failed)); code = 1; }
            }
            catch (Exception e) { Debug.LogError("[UEParity] FAIL " + e); code = 1; }
            EditorApplication.Exit(code);
        }

        static void PreparePipeline()
        {
            var asset = GraphicsSettings.currentRenderPipeline as UniversalRenderPipelineAsset;
            if (asset != null)
            {
                asset.supportsHDR = true;
                asset.colorGradingMode = ColorGradingMode.HighDynamicRange;
                asset.shadowDistance = 60f;
                asset.maxAdditionalLightsCount = 8;
            }
            foreach (string guid in AssetDatabase.FindAssets("t:UniversalRendererData"))
            {
                var rd = AssetDatabase.LoadAssetAtPath<UniversalRendererData>(AssetDatabase.GUIDToAssetPath(guid));
                if (rd != null && rd.postProcessData == null)
                    rd.postProcessData = AssetDatabase.LoadAssetAtPath<PostProcessData>(
                        "Packages/com.unity.render-pipelines.universal/Runtime/Data/PostProcessData.asset");
            }
        }

        static void RenderOne(string treePath, string outRoot, string repo, string export, string reports,
            int res, int frames, List<int> only)
        {
            EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
            string id = Path.GetFileNameWithoutExtension(treePath);
            var tree = TreeJson.ParseObject(File.ReadAllText(treePath, Encoding.UTF8));
            var assets = new UeAssets(repo, export);
            var comp = new UeCompiler(assets);
            comp.SetFlags(Arg("-flags"));   // compiler switches of the UE run being compared (e.g. dsyn)
            string rep = reports != null ? Path.Combine(reports, id + ".report.json") : null;
            bool compat = rep != null && File.Exists(rep);
            if (compat) comp.ApplyCompat(TreeJson.ParseObject(File.ReadAllText(rep, Encoding.UTF8)));
            var ct = comp.Compile(tree);

            string stageComp = ArgOf("-stageComponent");
            UeStage.StageComponent = stageComp;
            var cam = UeStage.Build(assets, ct, res, out var notes);
            var warnings = new List<string>(notes);
            warnings.AddRange(ct.unityNotes);
            var root = new GameObject("tree_" + ct.effectId).transform;
            var argv = Environment.GetCommandLineArgs();
            bool bgOnly = argv.Contains("-bgOnly"), noSky = argv.Contains("-noSky"), dumpHdr = argv.Contains("-dumpHdr");
            var seq = bgOnly ? new UeSequencer() : UeSceneBuilder.Build(assets, ct, root, warnings);
            // bench stage + screen layer (ParityStage); null unless -stageSpec DIR holds <id>.stage.json → original behaviour
            var stage = ParityStage.Load(Arg("-stageSpec"), id);
            stage?.BuildStatic();
            if (bgOnly) id += stageComp != null ? "__c_" + stageComp : noSky ? "__bgnosky" : "__bg";
            if (noSky) { cam.clearFlags = CameraClearFlags.SolidColor; cam.backgroundColor = Color.black; RenderSettings.skybox = null; }

            string outDir = Path.Combine(outRoot, id);
            Directory.CreateDirectory(outDir);
            bool urpPost = Py.Truthy(Py.Get(UeStage.Calib, "urp_post"));
            var hdr = new RenderTexture(res, res, 24, RenderTextureFormat.ARGBHalf, RenderTextureReadWrite.Linear) { antiAliasing = 4 };
            var rt = urpPost ? new RenderTexture(res, res, 24, RenderTextureFormat.ARGB32, RenderTextureReadWrite.sRGB) { antiAliasing = 4 }
                             : new RenderTexture(res, res, 0, RenderTextureFormat.ARGB32, RenderTextureReadWrite.Linear);
            var post = urpPost ? null : new UePostChain();
            post?.LoadCalib(UeStage.Calib);
            stage?.Attach(cam, post);
            var tex = new Texture2D(res, res, TextureFormat.RGB24, false, true);
            RenderTexture accum = null;
            cam.targetTexture = urpPost ? rt : hdr;
            // warm-up render: material/shader variants and light setup settle before the first kept frame
            seq.SetFrame(0);
            stage?.BeginFrame(0);
            cam.Render();
            for (int i = 0; i < frames; i++)
            {
                if (only.Count > 0 && !only.Contains(i)) continue;
                seq.SetFrame(i);
                stage?.BeginFrame(i);
                if (Environment.GetCommandLineArgs().Contains("-debugActors"))
                    foreach (var l in UnityEngine.Object.FindObjectsOfType<Light>())
                        Debug.Log($"[UEParity][dbg] f{i} light {l.name} type={l.type} en={l.enabled} act={l.gameObject.activeInHierarchy} I={l.intensity} range={l.range} col={l.color} pos={l.transform.position} mode={l.renderMode}");
                if (Environment.GetCommandLineArgs().Contains("-debugActors"))
                    foreach (var r in root.GetComponentsInChildren<Renderer>(true))
                    {
                        var mf = r.GetComponent<MeshFilter>();
                        var m = r.sharedMaterial;
                        Debug.Log($"[UEParity][dbg] f{i} {r.name} active={r.gameObject.activeInHierarchy} pos={r.transform.position} scl={r.transform.lossyScale} " +
                                  $"verts={(mf && mf.sharedMesh ? mf.sharedMesh.vertexCount : -1)} bounds={r.bounds} shader={(m ? m.shader.name : "null")} q={(m ? m.renderQueue : -1)} " +
                                  $"P4={(m && m.HasProperty("_P4") ? m.GetVector("_P4").ToString() : "-")} int={(m && m.HasProperty("_Intensity") ? m.GetFloat("_Intensity") : -1)} " +
                                  $"add={(m && m.HasProperty("_Additive") ? m.GetFloat("_Additive") : -1)} lit={(m && m.HasProperty("_Lit") ? m.GetFloat("_Lit") : -1)} src={(m && m.HasProperty("_SrcBlend") ? m.GetFloat("_SrcBlend") : -1)} dst={(m && m.HasProperty("_DstBlend") ? m.GetFloat("_DstBlend") : -1)} " +
                                  $"lut={(m && m.HasProperty("_LUTTex") && m.GetTexture("_LUTTex") is Texture2D lt ? lt.name + " c128=" + lt.GetPixel(128, 0) + " c230=" + lt.GetPixel(230, 0) : "null")} " +
                                  $"st={(m && m.HasProperty("_StructTex") && m.GetTexture("_StructTex") is Texture2D st ? st.name + " " + st.width + " c=" + st.GetPixel(st.width / 2, st.height / 2) : "null")} capk={(m && m.HasProperty("_CapKill") ? m.GetFloat("_CapKill") : -1)} " +
                                  $"basemap={(m && m.HasProperty("_BaseMap") && m.GetTexture("_BaseMap") is Texture2D bm ? bm.name + " " + bm.width + "x" + bm.height + " c=" + bm.GetPixel(bm.width / 2, bm.height / 2) : "null")} basecol={(m && m.HasProperty("_BaseColor") ? m.GetColor("_BaseColor").ToString() : "-")} met={(m && m.HasProperty("_Metallic") ? m.GetFloat("_Metallic") : -1)} sm={(m && m.HasProperty("_Smoothness") ? m.GetFloat("_Smoothness") : -1)}");
                    }
                cam.Render();
                RenderTexture src = hdr;
                if (post != null && seq.HasVat)
                {
                    // UE motion blur (amount 0.5) smears the VAT's per-frame vertex jumps along their
                    // velocity: average N renders with the VAT pushed to s in [-0.25, 0.25] of that
                    // velocity; nothing else moves between the sub-samples
                    if (accum == null) accum = new RenderTexture(res, res, 0, RenderTextureFormat.ARGBHalf, RenderTextureReadWrite.Linear);
                    var prevA = RenderTexture.active; RenderTexture.active = accum; GL.Clear(false, true, Color.clear); RenderTexture.active = prevA;
                    const int N = 8;
                    for (int k = 0; k < N; k++)
                    {
                        Shader.SetGlobalFloat("_UeVatBlur", ((k + 0.5f) / N - 0.5f) * 0.5f);
                        cam.Render();
                        post.Accumulate(hdr, accum, 1f / N);
                    }
                    Shader.SetGlobalFloat("_UeVatBlur", 0f);
                    src = accum;
                }
                if (dumpHdr) DumpHdr(src, Path.Combine(outDir, i.ToString("D4") + ".hdr.bin"));
                if (post != null) { if (stage != null && stage.HasScreen) stage.ApplyPost(i, src, rt); else post.Apply(src, rt); }
                var prev = RenderTexture.active;
                RenderTexture.active = rt;
                tex.ReadPixels(new Rect(0, 0, res, res), 0, 0);
                tex.Apply(false);
                RenderTexture.active = prev;
                File.WriteAllBytes(Path.Combine(outDir, i.ToString("D4") + ".png"), tex.EncodeToPNG());
            }
            cam.targetTexture = null;
            rt.Release(); hdr.Release();
            if (accum != null) { accum.Release(); UnityEngine.Object.DestroyImmediate(accum); }
            UnityEngine.Object.DestroyImmediate(rt);
            UnityEngine.Object.DestroyImmediate(hdr);
            UnityEngine.Object.DestroyImmediate(tex);

            if (stage != null) warnings.AddRange(stage.notes);
            var sb = new StringBuilder();
            sb.Append("{\"clip\":\"").Append(id).Append("\",\"frames\":").Append(frames).Append(",\"fps\":30,\"res\":").Append(res);
            sb.Append(",\"execution\":\"ue_parity\",\"compiler\":\"tree_compile_b@2026-09-26 EXEC_V2\"");
            sb.Append(",\"compat_from_report\":").Append(compat ? "true" : "false");
            sb.Append(",\"actors\":").Append(ct.actors.Count).Append(",\"elements\":").Append(ct.elements.Count);
            sb.Append(",\"degraded\":[").Append(string.Join(",", ct.degraded.Select(Q))).Append("]");
            sb.Append(",\"unity_warnings\":[").Append(string.Join(",", warnings.Select(Q))).Append("]");
            sb.Append(",\"made\":{").Append(string.Join(",", ct.elements.Select(e => Q(Py.S(e, "id")) + ":" + Q(Py.S(e, "made") ?? "-")))).Append("}");
            sb.Append("}");
            File.WriteAllText(Path.Combine(outDir, "meta.json"), sb.ToString(), new UTF8Encoding(false));
            Debug.Log($"[UEParity] {id}: actors={ct.actors.Count} degraded={ct.degraded.Count} warnings={warnings.Count} -> {outDir}");
        }

        /// <summary>Raw linear scene colour before the post chain: int32 w, int32 h, float32 RGB rows (top row first).</summary>
        static void DumpHdr(RenderTexture hdr, string path)
        {
            var desc = new RenderTextureDescriptor(hdr.width, hdr.height, RenderTextureFormat.ARGBFloat, 0) { sRGB = false };
            var tmp = RenderTexture.GetTemporary(desc);
            Graphics.Blit(hdr, tmp);
            var prev = RenderTexture.active;
            RenderTexture.active = tmp;
            var t = new Texture2D(hdr.width, hdr.height, TextureFormat.RGBAFloat, false, true);
            t.ReadPixels(new Rect(0, 0, hdr.width, hdr.height), 0, 0);
            RenderTexture.active = prev;
            RenderTexture.ReleaseTemporary(tmp);
            var px = t.GetPixels();
            using (var bw = new BinaryWriter(File.Create(path)))
            {
                bw.Write(hdr.width); bw.Write(hdr.height);
                for (int y = hdr.height - 1; y >= 0; y--)
                    for (int x = 0; x < hdr.width; x++) { var c = px[y * hdr.width + x]; bw.Write(c.r); bw.Write(c.g); bw.Write(c.b); }
            }
            UnityEngine.Object.DestroyImmediate(t);
        }

        static string Q(string s) => "\"" + (s ?? "").Replace("\\", "\\\\").Replace("\"", "\\\"").Replace("\n", " ") + "\"";

        static string ArgOf(string name) => Arg(name);

        static string Arg(string name)
        {
            var args = Environment.GetCommandLineArgs();
            for (int i = 0; i < args.Length - 1; i++)
                if (string.Equals(args[i], name, StringComparison.OrdinalIgnoreCase)) return args[i + 1];
            return null;
        }
    }
}
