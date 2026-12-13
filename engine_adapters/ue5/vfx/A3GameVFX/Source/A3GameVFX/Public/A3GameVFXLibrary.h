#pragma once

#include "Kismet/BlueprintFunctionLibrary.h"
#include "A3GameVFXLibrary.generated.h"

class UNiagaraComponent;
class UNiagaraSystem;
class USceneComponent;

UCLASS()
class A3GAMEVFX_API UA3GameVFXLibrary : public UBlueprintFunctionLibrary
{
    GENERATED_BODY()

public:
    UFUNCTION(BlueprintCallable, Category="A3 Game|VFX", meta=(WorldContext="WorldContext"))
    static UNiagaraComponent* PlayNiagara(const UObject* WorldContext, UNiagaraSystem* System,
        const FTransform& Transform, USceneComponent* AttachTo = nullptr, FName Socket = NAME_None);

    UFUNCTION(BlueprintCallable, Category="A3 Game|VFX")
    static void StopNiagara(UNiagaraComponent* Effect);
};
