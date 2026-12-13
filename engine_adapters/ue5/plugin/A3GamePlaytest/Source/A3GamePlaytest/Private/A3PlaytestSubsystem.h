#pragma once

#include "CoreMinimal.h"
#include "Dom/JsonObject.h"
#include "InputCoreTypes.h"
#include "Subsystems/WorldSubsystem.h"
#include "A3PlaytestSubsystem.generated.h"

class FSlateVirtualUserHandle;

UCLASS()
class UA3PlaytestSubsystem : public UTickableWorldSubsystem
{
    GENERATED_BODY()

public:
    void Initialize(FSubsystemCollectionBase& Collection) override;
    void Deinitialize() override;
    bool DoesSupportWorldType(EWorldType::Type WorldType) const override;
    bool IsTickable() const override;
    TStatId GetStatId() const override;
    void Tick(float DeltaTime) override;

private:
    struct FAction
    {
        FString Kind;
        FKey Key;
        double X = 0.5;
        double Y = 0.5;
        double ToX = 0.5;
        double ToY = 0.5;
        FString Button;
        int32 Start = 0;
        int32 Release = 0;
    };

    bool ReadRequest();
    void Finish(const FString& Status, const FString& Error = FString());
    bool SendKey(const FKey& Key, bool bPressed, int32 Index);
    bool SendPointer(const FString& Phase, double X, double Y, const FString& Button, int32 Index);
    void CloseSlateVirtualUser();
    void Capture();

    FString RequestFile;
    FString Output;
    FString PendingFrame;
    TSharedPtr<FJsonObject> Report;
    TSharedPtr<FJsonObject> Initial;
    TArray<FAction> Actions;
    TArray<TSharedPtr<FJsonValue>> InputTrace;
    FKey HeldKey;
    TSet<FKey> HeldButtons;
    FVector2D LastPointer = FVector2D(-1.0, -1.0);
    int32 NativeSlateUser = INDEX_NONE;
    TSharedPtr<FSlateVirtualUserHandle> NativeSlateUserHandle;
    TSet<FKey> SlateHeldButtons;
    FVector2D LastSlatePointer = FVector2D(-1.0, -1.0);
    int32 ActionIndex = 0;
    int32 Frame = 0;
    int32 TargetFrames = 0;
    int32 Fps = 0;
    double OldFixedDelta = 0;
    bool bOldFixed = false;
    bool bViewportSeen = false;
    bool bClockChanged = false;
    bool bActive = false;
};
