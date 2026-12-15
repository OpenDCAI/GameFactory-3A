using System;
using System.Collections.Generic;
using UnityEngine;

namespace VFXGen.UEParity
{
    /// <summary>
    /// UE's default post chain on a linear HDR frame: six Gaussian bloom stages (UE defaults: sizes
    /// 0.3/1/2/10/30/64 % of view width x BloomSizeScale 4, tints .3465/.138/.1176/.066/.066/.061,
    /// tint scale 1/6, intensity .675, threshold -1), fixed exposure, natural vignette (.4) and the
    /// FilmToneMap colour pipeline (UePost.shader). Constants live in stage_calib.json.
    /// </summary>
    public sealed class UePostChain
    {
        public float exposureEv = -1.46f, vignette = 0.4f, bloomIntensity = 0.675f, bloomSizeScale = 4f, saturation = 1f;
        public bool flipY, nanMark;
        public float[] sizes = { 0.3f, 1f, 2f, 10f, 30f, 64f };
        public float[] tints = { 0.3465f, 0.138f, 0.1176f, 0.066f, 0.066f, 0.061f };
        readonly Material mat;

        public UePostChain()
        {
            var sh = Shader.Find("VFXGen/UEParity/Post");
            if (sh == null) throw new InvalidOperationException("shader VFXGen/UEParity/Post not found");
            mat = new Material(sh);
        }

        public void LoadCalib(Dictionary<string, object> c)
        {
            exposureEv = (float)Py.F(c, "exposure_ev", exposureEv);
            vignette = (float)Py.F(c, "vignette", vignette);
            bloomIntensity = (float)Py.F(c, "bloom_intensity", bloomIntensity);
            bloomSizeScale = (float)Py.F(c, "bloom_size_scale", bloomSizeScale);
            saturation = (float)Py.F(c, "saturation", saturation);
            flipY = Py.Truthy(Py.Get(c, "post_flip_y"));
            nanMark = Py.Truthy(Py.Get(c, "nan_mark"));
        }

        static RenderTexture Tmp(int w, int h)
        {
            var r = RenderTexture.GetTemporary(new RenderTextureDescriptor(w, h, RenderTextureFormat.ARGBHalf, 0) { sRGB = false });
            r.wrapMode = TextureWrapMode.Clamp;
            r.filterMode = FilterMode.Bilinear;
            return r;
        }

        /// <summary>dst += src * w (Accumulate pass; orientation preserved like the bloom passes).</summary>
        public void Accumulate(RenderTexture src, RenderTexture dst, float w)
        {
            mat.SetFloat("_FlipY", flipY ? 1f : 0f);
            mat.SetVector("_Tint", new Vector4(w, w, w, 0));
            Graphics.Blit(src, dst, mat, 3);
        }

        public void Apply(RenderTexture hdr, RenderTexture dst)
        {
            int w = hdr.width, h = hdr.height;
            // every Blit through UePost's pass-through vertex stage flips once on D3D: correct each pass
            mat.SetFloat("_FlipY", flipY ? 1f : 0f);
            // downsample pyramid: level k = 1/2^(k+1)
            var pyr = new List<RenderTexture>();
            RenderTexture src = hdr;
            for (int k = 0; k < 6; k++)
            {
                var d = Tmp(Math.Max(1, w >> (k + 1)), Math.Max(1, h >> (k + 1)));
                Graphics.Blit(src, d, mat, 1);
                pyr.Add(d);
                src = d;
            }
            var bloom = Tmp(w / 2, h / 2);
            bloom.wrapMode = TextureWrapMode.Clamp;
            var prev = RenderTexture.active;
            RenderTexture.active = bloom; GL.Clear(false, true, Color.clear); RenderTexture.active = prev;
            for (int i = 0; i < sizes.Length; i++)
            {
                // kernel radius in full-res pixels = size% * scale * width; sigma = radius / 3
                float sigmaFull = sizes[i] * 0.01f * bloomSizeScale * w / 3f;
                int k = 0;
                while (k < 5 && sigmaFull / (1 << (k + 1)) > 6f) k++;
                var lvl = pyr[k];
                float sigma = sigmaFull / (1 << (k + 1));
                var a = Tmp(lvl.width, lvl.height); var b = Tmp(lvl.width, lvl.height);
                mat.SetFloat("_Sigma", sigma);
                mat.SetVector("_BlurDir", new Vector2(1, 0)); Graphics.Blit(lvl, a, mat, 2);
                mat.SetVector("_BlurDir", new Vector2(0, 1)); Graphics.Blit(a, b, mat, 2);
                float t = tints[i] / 6f;
                mat.SetVector("_Tint", new Vector4(t, t, t, 0));
                Graphics.Blit(b, bloom, mat, 3);
                RenderTexture.ReleaseTemporary(a); RenderTexture.ReleaseTemporary(b);
            }
            mat.SetTexture("_BloomTex", bloom);
            mat.SetFloat("_BloomScale", bloomIntensity);
            mat.SetFloat("_Exposure", Mathf.Pow(2f, exposureEv));
            mat.SetFloat("_VignetteIntensity", vignette);
            mat.SetFloat("_Saturation", saturation);
            mat.SetFloat("_FlipY", flipY ? 1f : 0f);
            mat.SetFloat("_NanMark", nanMark ? 1f : 0f);
            Graphics.Blit(hdr, dst, mat, 0);
            foreach (var r in pyr) RenderTexture.ReleaseTemporary(r);
            RenderTexture.ReleaseTemporary(bloom);
        }
    }
}
