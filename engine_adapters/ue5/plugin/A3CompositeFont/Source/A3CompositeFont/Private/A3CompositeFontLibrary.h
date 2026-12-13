#pragma once

#include "Kismet/BlueprintFunctionLibrary.h"
#include "A3CompositeFontLibrary.generated.h"

class UFontFace;

UCLASS()
class UA3CompositeFontLibrary : public UBlueprintFunctionLibrary
{
    GENERATED_BODY()

public:
    UFUNCTION(BlueprintCallable, Category = "A3 Composite Font")
    static FString CreateRuntimeFont(UFontFace* Face, const FString& PackageName, int32 Size);
};
