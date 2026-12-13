#include "A3PlayerSave.h"

#include "Kismet/GameplayStatics.h"
#include "Modules/ModuleManager.h"
#include "Serialization/JsonReader.h"
#include "Serialization/JsonSerializer.h"

IMPLEMENT_MODULE(FDefaultModuleImpl, A3GameSave);

static bool ValidSlot(const FString& Slot)
{
    if (Slot.IsEmpty() || Slot.Len() > 48)
        return false;
    for (TCHAR Character : Slot)
    {
        if (!(Character >= 'a' && Character <= 'z') &&
            !(Character >= '0' && Character <= '9') && Character != '_' && Character != '-')
            return false;
    }
    return true;
}

bool UA3PlayerSave::IsValidProgress() const
{
    TSharedPtr<FJsonObject> State;
    return Version > 0 && FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(StateJson), State)
        && State.IsValid();
}

bool UA3PlayerSave::SaveToSlot(const FString& Slot, int32 UserIndex)
{
    return ValidSlot(Slot) && UserIndex >= 0 && IsValidProgress()
        && UGameplayStatics::SaveGameToSlot(this, TEXT("a3game_") + Slot, UserIndex);
}

UA3PlayerSave* UA3PlayerSave::LoadFromSlot(const FString& Slot, int32 UserIndex)
{
    if (!ValidSlot(Slot) || UserIndex < 0)
        return nullptr;
    auto* Progress = Cast<UA3PlayerSave>(UGameplayStatics::LoadGameFromSlot(TEXT("a3game_") + Slot, UserIndex));
    return Progress && Progress->IsValidProgress() ? Progress : nullptr;
}
