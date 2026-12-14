// The UE blocks below are carried over verbatim from the UE screen-layer materials; change them only together with UE.
// UE screen layer (tree_compile_b apply_screen_layer) for the UE-parity executor:
//   pass 0 Grade:  = UePost pass 0 (bloom + exposure + natural vignette + FilmToneMap) + UE ColorCorrect
//                  (ColorSaturation / Contrast / Gain / Offset of the camera PostProcessSettings tracks) + SceneFringe
//   pass 1 Screen: M_PP_Screen_v4 = SCREEN_PP_HLSL verbatim (Scene Color After Tonemapping, PostProcessInput0 = pass 0 output)
//   pass 2 Style:  M_PP_Style_v2  = STYLE_HLSL verbatim (PostProcessInput0 = pass 1 output; SceneDepth from the camera depth)
// UV is UE screen UV (0,0 = top-left); sampling goes through TexUV() so orientation matches the frame written to PNG.
Shader "VFXGen/UEParity/ParityScreen"
{
    Properties { _MainTex("Tex", 2D) = "black" {} }
    HLSLINCLUDE
    #include "Packages/com.unity.render-pipelines.core/ShaderLibrary/Common.hlsl"
    TEXTURE2D(_MainTex); SAMPLER(sampler_MainTex);
    TEXTURE2D(_BloomTex); SAMPLER(sampler_BloomTex);
    TEXTURE2D(_ParityDepth); SAMPLER(sampler_ParityDepth);
    SAMPLER(sampler_LinearClamp);
    float4 _MainTex_TexelSize;
    float _Exposure, _VignetteIntensity, _BloomScale, _Saturation, _Fringe;
    float _FlipY, _UvTopIsOne, _HasDepth, _DepthFlip, _DebugDepth;
    float RadialStrength;
    float RadialCX;
    float RadialCY;
    float ShockRadius;
    float ShockWidth;
    float ShockStrength;
    float ShockCX;
    float ShockCY;
    float VigAmount;
    float VigR;
    float VigG;
    float VigB;
    float Invert;
    float Pixelate;
    float Fisheye;
    float RippleAmp;
    float RipplePhase;
    float HazeAmp;
    float HazeCX;
    float HazeCY;
    float HazeR;
    float HazePhase;
    float EdgeBlur;
    float GhostAmp;
    float GhostDX;
    float Noise;
    float NoiseSeed;
    float Scan;
    float ScanPhase;
    float GlitchAmp;
    float GlitchSeed;
    float KeepR;
    float KeepG;
    float KeepB;
    float KeepAmt;
    float KeepTol;
    float Posterize;
    float Halftone;
    float HalftoneSize;
    float Outline;
    float OutlineThick;
    float OutR;
    float OutG;
    float OutB;
    float Ink;
    float Thermal;
    float Speed;
    float SpeedCX;
    float SpeedCY;
    float SpeedDensity;
    float SpeedSeed;
    float Drops;
    float DropsDensity;
    float DropsPhase;
    float Frost;
    float FrostAmt;
    float Sketch;
    float FocusDist;
    float FocusRange;
    float FocusAmt;
    struct A { float4 pos : POSITION; float2 uv : TEXCOORD0; };
    struct V { float4 cs : SV_POSITION; float2 uv : TEXCOORD0; };
    V vert(A a)
    {
        V o;
        o.cs = float4(a.pos.xy * 2.0 - 1.0, 0.5, 1.0);
        o.uv = a.uv;
        if (_FlipY > 0.5) o.uv.y = 1.0 - o.uv.y;
        return o;
    }
    // UE screen UV <-> texture UV of this blit
    float2 TexUV(float2 uvUE) { return float2(uvUE.x, _UvTopIsOne > 0.5 ? 1.0 - uvUE.y : uvUE.y); }
    // UE PostProcessInput0 after tonemapping is linear LDR (checked on post_057: posterize of the cream pillars gives
    // UE's grey, not the yellow an sRGB-encoded input gives); the LDR targets here hold sRGB-encoded values
    float3 ToLin(float3 c) { return c <= 0.04045 ? c / 12.92 : pow(abs((c + 0.055) / 1.055), 2.4); }
    float3 ToSrgb(float3 c) { c = max(c, 0.0); return c <= 0.0031308 ? c * 12.92 : 1.055 * pow(c, 1.0 / 2.4) - 0.055; }
    float4 STL(float2 uvUE, int id, bool filtered)
    {
        float2 t = TexUV(uvUE);
        if (id == 14) return float4(ToLin(SAMPLE_TEXTURE2D_LOD(_MainTex, sampler_LinearClamp, t, 0).rgb), 1.0);
        if (id == 1)
        {
            if (_HasDepth < 0.5) return float4(100000.0, 0, 0, 0);
            float2 td = float2(t.x, _DepthFlip > 0.5 ? 1.0 - t.y : t.y);
            return float4(100.0 * SAMPLE_TEXTURE2D_LOD(_ParityDepth, sampler_ParityDepth, td, 0).r, 0, 0, 0);   // UE SceneDepth (cm, view axis); ParityDepth pass writes metres
        }
        return float4(1e8, 0, 0, 0);   // 13 CustomDepth: not available (thermal subject mask off, reported)
    }
    ENDHLSL
    SubShader
    {
        Cull Off ZWrite Off ZTest Always
        Pass
        {
            Name "Grade"
            HLSLPROGRAM
            #pragma vertex vert
            #pragma fragment frag
            #include "ParityTonemap.hlsl"
            float4 frag(V i) : SV_Target
            {
                float3 scene;
                if (_Fringe > 0.0)
                {
                    float2 d = i.uv - 0.5; float k = _Fringe * 0.0025;
                    scene = float3(SAMPLE_TEXTURE2D(_MainTex, sampler_MainTex, i.uv + d * k).r,
                                   SAMPLE_TEXTURE2D(_MainTex, sampler_MainTex, i.uv).g,
                                   SAMPLE_TEXTURE2D(_MainTex, sampler_MainTex, i.uv - d * k).b);
                }
                else scene = SAMPLE_TEXTURE2D(_MainTex, sampler_MainTex, i.uv).rgb;
                float3 bloom = SAMPLE_TEXTURE2D(_BloomTex, sampler_BloomTex, i.uv).rgb;
                float3 lin = (scene + bloom * _BloomScale) * _Exposure;
                float2 vp = (i.uv - 0.5) * 2.0 * _VignetteIntensity;
                float t2 = dot(vp, vp);
                lin *= 1.0 / ((t2 + 1.0) * (t2 + 1.0));
                float3 c = CombineLUT(lin);
                return float4(saturate(LinearToSrgb(c)), 1);
            }
            ENDHLSL
        }
        Pass
        {
            Name "Screen"
            HLSLPROGRAM
            #pragma vertex vert
            #pragma fragment frag
            float4 ScreenPP(float2 UV)
            {
    float2 c = float2(0.5, 0.5);
                float2 uv0 = UV;
                float2 uv = uv0;
                {
                    float2 d = uv - c; float r2 = dot(d, d);
                    uv = c + d * (1.0 - Fisheye * 1.0 * r2);
                }
                uv += RippleAmp * 0.012 * float2(sin(uv.y * 38.0 + RipplePhase), cos(uv.x * 31.0 + RipplePhase * 1.3));
                {
                    float2 d = uv - float2(HazeCX, HazeCY); float m = 1.0 - smoothstep(HazeR * 0.5, HazeR, length(d));
                    uv += m * HazeAmp * 0.008 * float2(sin(uv.y * 70.0 + HazePhase * 9.0), sin(uv.x * 55.0 + HazePhase * 6.0) * 0.5);
                }
                float ring = 0.0;
                {
                    float2 d2 = uv - float2(ShockCX, ShockCY); float r2 = length(d2);
                    ring = exp(-pow((r2 - ShockRadius) / max(ShockWidth, 1e-3), 2.0));
                    uv -= (d2 / max(r2, 1e-4)) * ring * ShockStrength * 0.06;
                }
                float gband = 0.0;
                if (GlitchAmp > 0.0)
                {
                    float band = floor(uv.y * 14.0);
                    float h = frac(sin(band * 12.9898 + GlitchSeed * 78.233) * 43758.5453);
                    gband = step(1.0 - GlitchAmp * 0.55, h);
                    uv.x += gband * (h - 0.5) * 0.12 * GlitchAmp;
                }
                if (Pixelate > 0.0) uv = (floor(uv / Pixelate) + 0.5) * Pixelate;
                float3 col = float3(0.0, 0.0, 0.0);
                float2 d1 = uv - float2(RadialCX, RadialCY);
                float edge = EdgeBlur * smoothstep(0.15, 0.7, length(uv0 - c)) * 0.05;
                const int N = 12;
                for (int i = 0; i < N; i++)
                {
                    float t = (float)i / (float)(N - 1);
                    float a = t * 6.2831853;
                    float2 suv = uv - d1 * RadialStrength * 0.25 * t + float2(cos(a), sin(a)) * edge * (0.5 + 0.5 * frac(t * 3.7));
                    col += STL(saturate(suv), 14, false).rgb;
                }
                col /= (float)N;
                if (GhostAmp > 0.0)
                {
                    float2 g = float2(GhostDX, 0.0);
                    float3 c1 = STL(saturate(uv + g), 14, false).rgb;
                    float3 c2 = STL(saturate(uv - g), 14, false).rgb;
                    col = lerp(col, (col + c1 + c2) / 3.0, GhostAmp);
                }
                col *= 1.0 + ring * ShockStrength * 0.25;
                if (KeepAmt > 0.0)
                {
                    float3 kc = float3(KeepR, KeepG, KeepB);
                    float lum = dot(col, float3(0.299, 0.587, 0.114));
                    float cmax = max(col.r, max(col.g, col.b)); float cmin = min(col.r, min(col.g, col.b)); float cs = cmax - cmin;
                    float h = 0.0;
                    if (cs > 1e-4) { if (cmax == col.r) h = (col.g - col.b) / cs; else if (cmax == col.g) h = 2.0 + (col.b - col.r) / cs; else h = 4.0 + (col.r - col.g) / cs; }
                    h = frac(h / 6.0 + 1.0);
                    float kmax = max(kc.r, max(kc.g, kc.b)); float kmin = min(kc.r, min(kc.g, kc.b)); float ks = kmax - kmin; float hk = 0.0;
                    if (ks > 1e-4) { if (kmax == kc.r) hk = (kc.g - kc.b) / ks; else if (kmax == kc.g) hk = 2.0 + (kc.b - kc.r) / ks; else hk = 4.0 + (kc.r - kc.g) / ks; }
                    hk = frac(hk / 6.0 + 1.0);
                    float hd = abs(h - hk); hd = min(hd, 1.0 - hd);
                    float keep = (1.0 - smoothstep(KeepTol * 0.08, KeepTol * 0.17, hd)) * smoothstep(0.06, 0.18, cs / max(cmax, 1e-3)) * smoothstep(0.25, 0.5, cmax);   // 亮度门:深褐地面和橙色火同色相,只留亮的
                    col = lerp(col, lerp(float3(lum, lum, lum), col, keep), KeepAmt);
                }
                col = lerp(col, 1.0 - col, Invert);
                col = lerp(col, float3(frac(GlitchSeed * 3.1), 1.0 - frac(GlitchSeed * 3.1), 0.2), gband * GlitchAmp * 0.35);
                {
                    float v = smoothstep(0.3, 0.85, length(uv0 - c));
                    col = lerp(col, float3(VigR, VigG, VigB), v * VigAmount);
                }
                {
                    float n = frac(sin(dot(uv0 * 1000.0 + NoiseSeed, float2(12.9898, 78.233))) * 43758.5453);
                    col += (n - 0.5) * Noise * 0.45;
                    col *= 1.0 - Scan * 0.35 * (0.5 + 0.5 * sin(uv0.y * 620.0 + ScanPhase));
                }
                return float4(ToSrgb(saturate(col)), 1.0);
            }
            float4 frag(V i) : SV_Target
            {
                float2 uvUE = float2(i.uv.x, _UvTopIsOne > 0.5 ? 1.0 - i.uv.y : i.uv.y);
                if (_DebugDepth > 1.5) return float4(uvUE, 0, 1);   // orientation probe: UE UV (0,0) must land top-left
                return ScreenPP(uvUE);
            }
            ENDHLSL
        }
        Pass
        {
            Name "Style"
            HLSLPROGRAM
            #pragma vertex vert
            #pragma fragment frag
            float4 StylePP(float2 UV)
            {
    float2 c = float2(0.5, 0.5);
                float2 uv0 = UV;
                float px = 1.0 / 768.0;
                float lum0 = dot(STL(uv0, 14, false).rgb, float3(0.299, 0.587, 0.114));
                // 镜头水滴:两层随机网格,每格按概率出一滴,椭圆、沿 y 下滑,滴内折射(采偏移后的画面)+ 很薄的边
                float dropMask = 0.0; float2 dropOff = float2(0, 0); float rim = 0.0;
                if (Drops > 0.0)
                {
                    for (int L = 0; L < 2; L++)
                    {
                        float dens = DropsDensity * (L == 0 ? 1.0 : 1.6);
                        float2 g = uv0 * float2(dens, dens * 1.3);
                        float2 cell = floor(g);
                        float h1 = frac(sin(dot(cell, float2(12.9898, 78.233)) + L * 3.7) * 43758.5453);
                        float h2 = frac(sin(dot(cell, float2(39.346, 11.135)) + L * 1.3) * 24634.6345);
                        if (h1 < Drops * 0.45)
                        {
                            float slide = frac(DropsPhase * (0.08 + 0.12 * h2) + h1);
                            float2 fc = frac(g) - float2(0.25 + 0.5 * h2, 0.15 + 0.7 * slide);
                            float rad = 0.10 + 0.14 * h2;
                            float d = length(fc / float2(0.8, 1.3));
                            float m = 1.0 - smoothstep(rad * 0.85, rad, d);
                            dropMask = max(dropMask, m);
                            dropOff += m * fc * 1.8 / dens;
                            rim = max(rim, smoothstep(rad * 0.7, rad * 0.9, d) * m);
                        }
                    }
                }
                // 镜头冰霜:三层平滑值噪声,从四边按覆盖度长进来
                float frost = 0.0;
                if (Frost > 0.0)
                {
                    float edgeD = min(min(uv0.x, 1.0 - uv0.x), min(uv0.y, 1.0 - uv0.y));
                    float n = 0.0; float amp = 0.55; float2 q = uv0 * 6.0;
                    for (int o = 0; o < 3; o++)
                    {
                        float2 ip = floor(q); float2 fp = frac(q); fp = fp * fp * (3.0 - 2.0 * fp);
                        float a0 = frac(sin(dot(ip, float2(127.1, 311.7))) * 43758.5453);
                        float a1 = frac(sin(dot(ip + float2(1, 0), float2(127.1, 311.7))) * 43758.5453);
                        float a2 = frac(sin(dot(ip + float2(0, 1), float2(127.1, 311.7))) * 43758.5453);
                        float a3 = frac(sin(dot(ip + float2(1, 1), float2(127.1, 311.7))) * 43758.5453);
                        n += amp * lerp(lerp(a0, a1, fp.x), lerp(a2, a3, fp.x), fp.y);
                        q *= 2.2; amp *= 0.5;
                    }
                    frost = smoothstep(Frost, Frost - 0.25, edgeD + (n - 0.45) * 0.35) * FrostAmt;
                }
                float2 uvS = uv0 + dropOff;
                float3 col = STL(saturate(uvS), 14, false).rgb;
                // 景深切换:按 SceneDepth 离对焦距离的远近做变半径圆盘模糊(半透特效不写深度,按其后方背景的深度算)
                if (FocusAmt > 0.0)
                {
                    float dep = STL(uv0, 1, false).r;
                    float coc = FocusAmt * smoothstep(0.0, max(FocusRange, 1.0), abs(dep - FocusDist)) * 0.02;
                    if (coc > 1e-4)
                    {
                        float3 acc = col;
                        for (int k = 0; k < 12; k++)
                        {
                            float a = k * 0.5236; float rr = (0.4 + 0.6 * frac(k * 0.618)) * coc;
                            acc += STL(saturate(uv0 + float2(cos(a), sin(a)) * rr), 14, false).rgb;
                        }
                        col = acc / 13.0;
                    }
                }
                if (frost > 0.0)
                {
                    float3 b = col;
                    b += STL(saturate(uvS + float2(4.0 * px, 1.0 * px)), 14, false).rgb;
                    b += STL(saturate(uvS - float2(4.0 * px, 1.0 * px)), 14, false).rgb;
                    b += STL(saturate(uvS + float2(1.0 * px, 4.0 * px)), 14, false).rgb;
                    b += STL(saturate(uvS - float2(1.0 * px, 4.0 * px)), 14, false).rgb;
                    b /= 5.0;
                    col = lerp(col, b * 0.5 + float3(0.42, 0.47, 0.52), saturate(frost));
                }
                col = lerp(col, col * 1.08 + rim * 0.18, dropMask * Drops);
                // 遮罩:人台 / 道具(CustomDepth)
                float cd = STL(uv0, 13, false).r;
                float subj = step(cd, 100000.0);
                // 色阶:在 gamma 空间量化,暗部不会整片压黑
                if (Posterize >= 2.0)
                {
                    float3 gq = pow(max(col, 1e-4), 1.0 / 2.2);
                    gq = floor(gq * Posterize + 0.5) / Posterize;
                    col = pow(gq, 2.2);
                }
                // 网点:按暗度在格子里画黑点
                if (Halftone > 0.0)
                {
                    float lum = pow(dot(col, float3(0.299, 0.587, 0.114)), 0.5);
                    float2 g = uv0 / HalftoneSize;
                    float2 fc = frac(g) - 0.5;
                    float r = length(fc);
                    float dark = saturate((0.7 - lum) / 0.7);
                    float dot_ = 1.0 - smoothstep(dark * 0.5 - 0.05, dark * 0.5 + 0.05, r);
                    col = lerp(col, col * (1.0 - dot_ * 0.85), Halftone);
                }
                // 描边:深度边(人台 / 道具)+ 颜色边(特效)
                float edge = 0.0;
                if (Outline > 0.0 || Ink > 0.0 || Sketch > 0.0)
                {
                    float t = OutlineThick * px;
                    float dC = STL(uv0, 1, false).r;
                    float dL = STL(uv0 - float2(t, 0), 1, false).r; float dR = STL(uv0 + float2(t, 0), 1, false).r;
                    float dU = STL(uv0 - float2(0, t), 1, false).r; float dD = STL(uv0 + float2(0, t), 1, false).r;
                    float de = (abs(dL - dR) + abs(dU - dD)) / max(dC, 1.0);
                    float lL = dot(STL(uv0 - float2(t, 0), 14, false).rgb, float3(0.299, 0.587, 0.114));
                    float lR = dot(STL(uv0 + float2(t, 0), 14, false).rgb, float3(0.299, 0.587, 0.114));
                    float lU = dot(STL(uv0 - float2(0, t), 14, false).rgb, float3(0.299, 0.587, 0.114));
                    float lD = dot(STL(uv0 + float2(0, t), 14, false).rgb, float3(0.299, 0.587, 0.114));
                    float ce = abs(lL - lR) + abs(lU - lD);
                    edge = saturate(smoothstep(0.008, 0.04, de) + smoothstep(0.08, 0.22, ce));
                }
                if (Outline > 0.0) col = lerp(col, float3(OutR, OutG, OutB), edge * Outline);
                // 水墨:去色、边加深并晕开、纸纹、压对比
                if (Ink > 0.0)
                {
                    float lum = dot(col, float3(0.299, 0.587, 0.114));
                    float wash = pow(saturate(lum * 1.15), 1.4);
                    float t2 = OutlineThick * px * 2.5;
                    float e2 = edge;
                    e2 = max(e2, 0.6 * saturate(abs(dot(STL(saturate(uv0 + float2(t2, t2)), 14, false).rgb, float3(0.299, 0.587, 0.114)) - lum0) * 4.0));
                    float paper = frac(sin(dot(floor(uv0 * 300.0), float2(12.9898, 78.233))) * 43758.5453) * 0.08;
                    float3 ink = float3(0.93, 0.9, 0.84) * (0.35 + 0.65 * wash) - e2 * 0.7 - paper;
                    col = lerp(col, saturate(ink), Ink);
                }
                // 素描:白纸 + 深边 + 中暗部两向排线(亮度先开方,暗场景不至于铺满)
                if (Sketch > 0.0)
                {
                    float lum = pow(dot(col, float3(0.299, 0.587, 0.114)), 0.45);
                    float h1 = step(0.6, frac((uv0.x + uv0.y) * 90.0)) * smoothstep(0.55, 0.35, lum);
                    float h2 = step(0.6, frac((uv0.x - uv0.y) * 90.0)) * smoothstep(0.3, 0.12, lum);
                    float3 sk = float3(0.96, 0.95, 0.9) - edge * 0.85 - h1 * 0.28 - h2 * 0.3;
                    col = lerp(col, saturate(sk), Sketch);
                }
                // 热成像:亮度 → 深蓝→紫→橙→白;人台 / 道具强制到橙红
                if (Thermal > 0.0)
                {
                    float lum = dot(col, float3(0.299, 0.587, 0.114));
                    float tt = max(lum, subj * 0.78);
                    float3 c0 = float3(0.02, 0.03, 0.35), c1 = float3(0.45, 0.05, 0.5), c2 = float3(1.0, 0.45, 0.05), c3 = float3(1.0, 1.0, 0.85);
                    float3 th = tt < 0.33 ? lerp(c0, c1, tt / 0.33) : (tt < 0.66 ? lerp(c1, c2, (tt - 0.33) / 0.33) : lerp(c2, c3, (tt - 0.66) / 0.34));
                    col = lerp(col, th, Thermal);
                }
                // 漫画集中线:从中心向外的黑白放射线,中心留空
                if (Speed > 0.0)
                {
                    float2 d = uv0 - float2(SpeedCX, SpeedCY);
                    float ang = atan2(d.y, d.x) / 6.2831853 + 0.5;
                    float r = length(d);
                    float idx = floor(ang * SpeedDensity + SpeedSeed);
                    float h = frac(sin(idx * 12.9898 + SpeedSeed * 3.1) * 43758.5453);
                    float h2 = frac(sin(idx * 78.233) * 24634.6345);
                    float line_ = step(0.55, frac(ang * SpeedDensity + SpeedSeed)) * step(0.35 + h2 * 0.2, r + h * 0.15);
                    float3 lc = h > 0.5 ? float3(0, 0, 0) : float3(1, 1, 1);
                    col = lerp(col, lc, line_ * Speed * 0.85 * smoothstep(0.25, 0.45, r));
                }
                return float4(ToSrgb(saturate(col)), 1.0);
            }
            float4 frag(V i) : SV_Target
            {
                float2 uvUE = float2(i.uv.x, _UvTopIsOne > 0.5 ? 1.0 - i.uv.y : i.uv.y);
                if (_DebugDepth > 0.5 && _DebugDepth < 1.5) { float d = STL(uvUE, 1, false).r; return float4(saturate(d / 1500.0).xxx, 1); }
                return StylePP(uvUE);
            }
            ENDHLSL
        }
    }
}
