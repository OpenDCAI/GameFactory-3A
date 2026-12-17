#include "A3CompositeFontLibrary.h"

#include "AssetRegistry/AssetRegistryModule.h"
#include "Engine/Font.h"
#include "Engine/FontFace.h"
#include "HAL/CriticalSection.h"
#include "Misc/PackageName.h"
#include "Misc/Paths.h"
#include "Misc/SecureHash.h"
#include "Modules/ModuleManager.h"
#include "UObject/Package.h"
#include "UObject/SavePackage.h"

IMPLEMENT_MODULE(FDefaultModuleImpl, A3CompositeFont)

FString UA3CompositeFontLibrary::CreateRuntimeFont(UFontFace* Face, const FString& PackageName, int32 Size)
{
    if (!Face || Size < 1 || Size > 1000 || !PackageName.StartsWith(TEXT("/Game/")) ||
        !FPackageName::IsValidLongPackageName(PackageName))
    {
        return TEXT("Expected a FontFace, a size from 1 to 1000 and a valid /Game package path");
    }
    const FString Filename = FPackageName::LongPackageNameToFilename(PackageName, FPackageName::GetAssetPackageExtension());
    const FString Destination = FPaths::ConvertRelativePathToFull(Filename).ToLower();
    const FTCHARToUTF8 DestinationUtf8(*Destination);
    const FString LockName = TEXT("A3CompositeFont-") +
        FMD5::HashBytes(reinterpret_cast<const uint8*>(DestinationUtf8.Get()), DestinationUtf8.Length());
    const FSystemWideCriticalSection DestinationLock(LockName);
    if (!DestinationLock.IsValid())
    {
        return TEXT("Could not lock the destination package; retry after other font operations finish: ") + PackageName;
    }

    const FString AssetName = FPackageName::GetLongPackageAssetName(PackageName);
    const FName TypefaceName(TEXT("Regular"));
    if (FPackageName::DoesPackageExist(PackageName) || FindPackage(nullptr, *PackageName))
    {
        const FString ObjectPath = PackageName + TEXT(".") + AssetName;
        const UFont* Existing = LoadObject<UFont>(nullptr, *ObjectPath);
        if (Existing && Existing->FontCacheType == EFontCacheType::Runtime &&
            Existing->LegacyFontSize == Size && Existing->CompositeFont.SubTypefaces.IsEmpty() &&
            Existing->CompositeFont.FallbackTypeface.Typeface.Fonts.IsEmpty())
        {
            const auto& Entries = Existing->CompositeFont.DefaultTypeface.Fonts;
            if (Entries.Num() == 1 && Entries[0].Name == TypefaceName && Entries[0].Font.GetFontFaceAsset() == Face)
            {
                return TEXT("unchanged");
            }
        }
        return TEXT("Destination package already exists with different contents: ") + PackageName;
    }

    UPackage* Package = CreatePackage(*PackageName);
    UFont* Font = NewObject<UFont>(Package, *AssetName, RF_Public | RF_Standalone | RF_Transactional);
    Font->FontCacheType = EFontCacheType::Runtime;
    Font->LegacyFontSize = Size;
    FTypefaceEntry Entry{TypefaceName};
    Entry.Font = FFontData(Face);
    Font->CompositeFont.DefaultTypeface.Fonts.Add(Entry);
    Font->MarkPackageDirty();

    FSavePackageArgs Args;
    Args.TopLevelFlags = RF_Public | RF_Standalone;
    if (!UPackage::SavePackage(Package, Font, *Filename, Args))
    {
        return TEXT("Could not save Runtime UFont: ") + PackageName;
    }
    FAssetRegistryModule::AssetCreated(Font);
    return TEXT("created");
}
