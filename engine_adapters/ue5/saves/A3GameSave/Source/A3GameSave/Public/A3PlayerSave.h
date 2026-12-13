#pragma once

#include "CoreMinimal.h"
#include "GameFramework/SaveGame.h"
#include "A3PlayerSave.generated.h"

UCLASS(BlueprintType)
class A3GAMESAVE_API UA3PlayerSave : public USaveGame
{
    GENERATED_BODY()

public:
    UPROPERTY(BlueprintReadWrite, SaveGame, Category = "A3 Game Save")
    int32 Version = 1;

    UPROPERTY(BlueprintReadWrite, SaveGame, Category = "A3 Game Save")
    FString StateJson = TEXT("{}");

    UFUNCTION(BlueprintCallable, Category = "A3 Game Save")
    bool SaveToSlot(const FString& Slot, int32 UserIndex = 0);

    UFUNCTION(BlueprintCallable, Category = "A3 Game Save")
    static UA3PlayerSave* LoadFromSlot(const FString& Slot, int32 UserIndex = 0);

private:
    bool IsValidProgress() const;
};
