#ifndef UE_PARITY_LIGHTING_INCLUDED
#define UE_PARITY_LIGHTING_INCLUDED
// needs Lighting.hlsl
// Non-directional translucency lighting: the volume stores irradiance without a direction, so
// the surface is lit regardless of its normal (sun + sky ambient + local point lights).
float3 UeTranslucentLighting(float3 positionWS)
{
    float3 c = _UeLitSun + _UeLitAmbient;
#if defined(_ADDITIONAL_LIGHTS)
    uint n = GetAdditionalLightsCount();
    for (uint li = 0u; li < n; ++li)
    {
        Light l = GetAdditionalLight(li, positionWS);
        c += l.color * l.distanceAttenuation * 0.5;
    }
#endif
    return c;
}

#endif
