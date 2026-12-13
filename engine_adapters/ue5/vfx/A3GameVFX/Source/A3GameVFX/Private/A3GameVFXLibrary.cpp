#include "A3GameVFXLibrary.h"
#include "Modules/ModuleManager.h"
#include "Components/SceneComponent.h"
#include "NiagaraComponent.h"
#include "NiagaraFunctionLibrary.h"
#include "NiagaraSystem.h"

IMPLEMENT_MODULE(FDefaultModuleImpl, A3GameVFX)

UNiagaraComponent* UA3GameVFXLibrary::PlayNiagara(const UObject* WorldContext, UNiagaraSystem* System,
    const FTransform& Transform, USceneComponent* AttachTo, FName Socket)
{
    if (!IsValid(System)) return nullptr;

    if (AttachTo)
    {
        if (!IsValid(AttachTo) || !AttachTo->IsRegistered() ||
            (!Socket.IsNone() && !AttachTo->DoesSocketExist(Socket))) return nullptr;
        return UNiagaraFunctionLibrary::SpawnSystemAttached(System, AttachTo, Socket,
            Transform.GetLocation(), Transform.Rotator(), Transform.GetScale3D(),
            EAttachLocation::KeepRelativeOffset, true, ENCPoolMethod::None, true, false);
    }
    if (!IsValid(WorldContext) || !WorldContext->GetWorld() || !Socket.IsNone()) return nullptr;
    return UNiagaraFunctionLibrary::SpawnSystemAtLocation(WorldContext, System,
        Transform.GetLocation(), Transform.Rotator(), Transform.GetScale3D(),
        true, true, ENCPoolMethod::None, false);
}

void UA3GameVFXLibrary::StopNiagara(UNiagaraComponent* Effect)
{
    if (IsValid(Effect)) Effect->DestroyComponent();
}
