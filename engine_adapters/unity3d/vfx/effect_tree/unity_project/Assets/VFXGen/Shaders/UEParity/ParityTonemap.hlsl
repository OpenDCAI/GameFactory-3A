// Copy of UePost.shader pass 0 (UE FilmToneMap / CombineLUT) with UE ColorCorrect inserted where UE applies
// ColorCorrectAll; used only by ParityPostChain (screen layer). UePost.shader itself is untouched.
#ifndef PARITY_TONEMAP_INCLUDED
#define PARITY_TONEMAP_INCLUDED
float _CCSat, _CCContrast;
float4 _CCGain, _CCOffset;
static const float3x3 sRGB_2_XYZ = { 0.4124564, 0.3575761, 0.1804375, 0.2126729, 0.7151522, 0.0721750, 0.0193339, 0.1191920, 0.9503041 };
static const float3x3 XYZ_2_sRGB = { 3.2409699419, -1.5373831776, -0.4986107603, -0.9692436363, 1.8759675015, 0.0415550574, 0.0556300797, -0.2039769589, 1.0569715142 };
static const float3x3 XYZ_2_AP1 = { 1.6410233797, -0.3248032942, -0.2364246952, -0.6636628587, 1.6153315917, 0.0167563477, 0.0117218943, -0.0082844420, 0.9883948585 };
static const float3x3 AP1_2_XYZ = { 0.6624541811, 0.1340042065, 0.1561876870, 0.2722287168, 0.6740817658, 0.0536895174, -0.0055746495, 0.0040607335, 1.0103391003 };
static const float3x3 XYZ_2_AP0 = { 1.0498110175, 0.0, -0.0000974845, -0.4959030231, 1.3733130458, 0.0982400361, 0.0, 0.0, 0.9912520182 };
static const float3x3 AP0_2_XYZ = { 0.9525523959, 0.0, 0.0000936786, 0.3439664498, 0.7281660966, -0.0721325464, 0.0, 0.0, 1.0088251844 };
static const float3x3 D65_2_D60 = { 1.01303, 0.00610531, -0.014971, 0.00769823, 0.998165, -0.00503203, -0.00284131, 0.00468516, 0.924507 };
static const float3x3 D60_2_D65 = { 0.987224, -0.00611327, 0.0159533, -0.00759836, 1.00186, 0.00533002, 0.00307257, -0.00509595, 1.08168 };
static const float3x3 Wide_2_XYZ = { 0.5441691, 0.2395926, 0.1666943, 0.2394656, 0.7021530, 0.0583814, -0.0023439, 0.0361834, 1.0552183 };
static const float3x3 BlueCorrect = { 0.9404372683, -0.0183068787, 0.0778696104, 0.0083786969, 0.8286599939, 0.1629613092, 0.0005471261, -0.0008833746, 1.0003362486 };
static const float3x3 BlueCorrectInv = { 1.06318, 0.0233956, -0.0865726, -0.0106337, 1.20632, -0.19569, -0.000590887, 0.00105248, 0.999538 };
static const float3 AP1_RGB2Y = float3(0.2722287168, 0.6740817658, 0.0536895174);

float rgb_2_saturation(float3 rgb)
{
    float minrgb = min(min(rgb.r, rgb.g), rgb.b), maxrgb = max(max(rgb.r, rgb.g), rgb.b);
    return (max(maxrgb, 1e-10) - max(minrgb, 1e-10)) / max(maxrgb, 1e-2);
}
float rgb_2_yc(float3 rgb)
{
    float r = rgb.r, g = rgb.g, b = rgb.b;
    float chroma = sqrt(max(b * (b - g) + g * (g - r) + r * (r - b), 0.0));
    return (b + g + r + 1.75 * chroma) / 3.0;
}
float sigmoid_shaper(float x) { float t = max(1.0 - abs(0.5 * x), 0.0); float y = 1.0 + sign(x) * (1.0 - t * t); return 0.5 * y; }
float glow_fwd(float ycIn, float gain, float mid)
{
    if (ycIn <= 2.0 / 3.0 * mid) return gain;
    if (ycIn >= 2.0 * mid) return 0.0;
    return gain * (mid / ycIn - 0.5);
}
float rgb_2_hue(float3 rgb)
{
    if (rgb.r == rgb.g && rgb.g == rgb.b) return 0.0;
    float hue = (180.0 / PI) * atan2(sqrt(3.0) * (rgb.g - rgb.b), 2.0 * rgb.r - rgb.g - rgb.b);
    return hue < 0.0 ? hue + 360.0 : hue;
}
float center_hue(float hue, float c)
{
    float h = hue - c;
    if (h < -180.0) h += 360.0; else if (h > 180.0) h -= 360.0;
    return h;
}

float3 FilmToneMap(float3 ColorAP1)
{
    const float FilmSlope = 0.88, FilmToe = 0.55, FilmShoulder = 0.26, FilmBlackClip = 0.0, FilmWhiteClip = 0.04;
    float3x3 AP1_2_AP0 = mul(XYZ_2_AP0, AP1_2_XYZ);
    float3x3 AP0_2_AP1 = mul(XYZ_2_AP1, AP0_2_XYZ);
    float3 ColorAP0 = mul(AP1_2_AP0, ColorAP1);
    float saturation = rgb_2_saturation(ColorAP0);
    float ycIn = rgb_2_yc(ColorAP0);
    float s = sigmoid_shaper((saturation - 0.4) / 0.2);
    float addedGlow = 1.0 + glow_fwd(ycIn, 0.05 * s, 0.08);
    ColorAP0 *= addedGlow;
    float hue = rgb_2_hue(ColorAP0);
    float centeredHue = center_hue(hue, 0.0);
    float hueWeight = smoothstep(0.0, 1.0, 1.0 - abs(2.0 * centeredHue / 135.0));
    hueWeight *= hueWeight;
    ColorAP0.r += hueWeight * saturation * (0.03 - ColorAP0.r) * (1.0 - 0.82);
    float3 WorkingColor = max(0.0, mul(AP0_2_AP1, ColorAP0));
    WorkingColor = lerp(dot(WorkingColor, AP1_RGB2Y), WorkingColor, 0.96);
    const float ToeScale = 1.0 + FilmBlackClip - FilmToe;
    const float ShoulderScale = 1.0 + FilmWhiteClip - FilmShoulder;
    const float InMatch = 0.18, OutMatch = 0.18;
    float ToeMatch;
    if (FilmToe > 0.8) ToeMatch = (1.0 - FilmToe - OutMatch) / FilmSlope + log10(InMatch);
    else
    {
        float bt = (OutMatch + FilmBlackClip) / ToeScale - 1.0;
        ToeMatch = log10(InMatch) - 0.5 * log((1.0 + bt) / (1.0 - bt)) * (ToeScale / FilmSlope);
    }
    float StraightMatch = (1.0 - FilmToe) / FilmSlope - ToeMatch;
    float ShoulderMatch = FilmShoulder / FilmSlope - StraightMatch;
    float3 LogColor = log10(max(WorkingColor, 1e-10));
    float3 StraightColor = FilmSlope * (LogColor + StraightMatch);
    float3 ToeColor = (-FilmBlackClip) + (2.0 * ToeScale) / (1.0 + exp((-2.0 * FilmSlope / ToeScale) * (LogColor - ToeMatch)));
    float3 ShoulderColor = (1.0 + FilmWhiteClip) - (2.0 * ShoulderScale) / (1.0 + exp((2.0 * FilmSlope / ShoulderScale) * (LogColor - ShoulderMatch)));
    ToeColor = LogColor < ToeMatch ? ToeColor : StraightColor;
    ShoulderColor = LogColor > ShoulderMatch ? ShoulderColor : StraightColor;
    float3 t = saturate((LogColor - ToeMatch) / (ShoulderMatch - ToeMatch));
    t = ShoulderMatch < ToeMatch ? 1.0 - t : t;
    t = (3.0 - 2.0 * t) * t * t;
    float3 ToneColor = lerp(ToeColor, ShoulderColor, t);
    ToneColor = lerp(dot(ToneColor, AP1_RGB2Y), ToneColor, 0.93);
    return max(0.0, ToneColor);
}

float3 CombineLUT(float3 linearSRGB)
{
    float3x3 sRGB_2_AP1 = mul(XYZ_2_AP1, mul(D65_2_D60, sRGB_2_XYZ));
    float3x3 AP1_2_sRGB = mul(XYZ_2_sRGB, mul(D60_2_D65, AP1_2_XYZ));
    float3x3 AP1_2_AP0 = mul(XYZ_2_AP0, AP1_2_XYZ);
    float3x3 AP0_2_AP1 = mul(XYZ_2_AP1, AP0_2_XYZ);
    float3 ColorAP1 = mul(sRGB_2_AP1, linearSRGB);
    // expand bright saturated colours outside sRGB (ExpandGamut 1)
    float LumaAP1 = dot(ColorAP1, AP1_RGB2Y);
    float3 ChromaAP1 = ColorAP1 / max(LumaAP1, 1e-8);
    float ChromaDistSqr = dot(ChromaAP1 - 1.0, ChromaAP1 - 1.0);
    float ExpandAmount = (1.0 - exp2(-4.0 * ChromaDistSqr)) * (1.0 - exp2(-4.0 * LumaAP1 * LumaAP1));
    float3x3 Wide_2_AP1 = mul(XYZ_2_AP1, Wide_2_XYZ);
    float3x3 ExpandMat = mul(Wide_2_AP1, AP1_2_sRGB);
    ColorAP1 = lerp(ColorAP1, mul(ExpandMat, ColorAP1), ExpandAmount);
    // saturation knob (ColorCorrectAll; 1 = UE default)
    ColorAP1 = lerp(dot(ColorAP1, AP1_RGB2Y), ColorAP1, _Saturation);
    // ParityScreen: UE ColorCorrect (PostProcessCombineLUTs.usf) with the screen layer's per-frame
    // PostProcessSettings ColorSaturation / ColorContrast / ColorGain / ColorOffset (gamma 1)
    if (abs(_CCSat - 1.0) > 1e-6) ColorAP1 = max(0.0, lerp(dot(ColorAP1, AP1_RGB2Y), ColorAP1, _CCSat));
    if (abs(_CCContrast - 1.0) > 1e-6) ColorAP1 = pow(max(ColorAP1, 0.0) * (1.0 / 0.18), _CCContrast) * 0.18;
    ColorAP1 = ColorAP1 * _CCGain.rgb + _CCOffset.rgb;
    float3x3 BlueCorrectAP1 = mul(AP0_2_AP1, mul(BlueCorrect, AP1_2_AP0));
    float3x3 BlueCorrectInvAP1 = mul(AP0_2_AP1, mul(BlueCorrectInv, AP1_2_AP0));
    ColorAP1 = lerp(ColorAP1, mul(BlueCorrectAP1, ColorAP1), 0.6);
    ColorAP1 = FilmToneMap(ColorAP1);
    ColorAP1 = lerp(ColorAP1, mul(BlueCorrectInvAP1, ColorAP1), 0.6);
    return max(0.0, mul(AP1_2_sRGB, ColorAP1));
}

float3 LinearToSrgb(float3 c)
{
    return c <= 0.0031308 ? c * 12.92 : 1.055 * pow(abs(c), 1.0 / 2.4) - 0.055;
}
#endif
