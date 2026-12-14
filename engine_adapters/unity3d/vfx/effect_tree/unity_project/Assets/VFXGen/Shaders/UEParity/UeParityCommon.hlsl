#ifndef UE_PARITY_COMMON_INCLUDED
#define UE_PARITY_COMMON_INCLUDED

// Global tree clock (MPC_Tree.TreeTime): set once per frame by UeSequencer.
float _TreeTime;
// VAT motion-blur sub-sample: position = p(t) + _UeVatBlur * (p(t) - p(t - 1/30)), i.e. UE's
// velocity-buffer blur (amount 0.5, centred) rebuilt by averaging renders (UeParityRenderer). 0 outside.
float _UeVatBlur;
// Lighting response of UE translucent lit surfaces (TLM_VolumetricNonDirectional): the sun's
// colour/illuminance and the sky ambient, calibrated against the UE stage (UeStage.cs).
float3 _UeLitSun;
float3 _UeLitAmbient;
// 1 = flip the pixel normal of back faces before the Fresnel term (TwoSidedSign); 0 = vertex normal as is
float _UeFresnelFlip;
// debug view: 0 off, 1 = (field alpha, CapKill mask, normal.y*0.5+0.5)
float _UeDebug;

// HLSL pow() of a non-positive base is undefined; UE's Custom nodes rely on pow(0, x) = 0 (x > 0)
// and pow(x, 0) = 1.
float UePow(float b, float e)
{
    return e == 0.0 ? 1.0 : (b <= 0.0 ? 0.0 : pow(b, e));
}

// MaterialExpressionFresnel: BaseReflectFraction 0.04, ClampedPow on |1 - max(N.V, 0)|.
float UeFresnel(float3 N, float3 V, float exponent)
{
    float b = max(abs(1.0 - max(dot(N, V), 0.0)), 1e-4);
    return 0.04 + 0.96 * pow(b, exponent);
}

// Unity world (m, Y-up) <-> UE world (cm, Z-up): UE (X,Y,Z) = (z, x, y) * 100.
float3 UnityToUeCm(float3 w) { return float3(w.z, w.x, w.y) * 100.0; }
float3 UeCmToUnity(float3 u) { return float3(u.y, u.z, u.x) * 0.01; }
float3 UnityDirToUe(float3 d) { return float3(d.z, d.x, d.y); }

#endif
