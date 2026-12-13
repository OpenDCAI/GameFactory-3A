using UnrealBuildTool;

public class A3CompositeFont : ModuleRules
{
    public A3CompositeFont(ReadOnlyTargetRules Target) : base(Target)
    {
        PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;
        PrivateDependencyModuleNames.AddRange(new[] { "Core", "CoreUObject", "Engine", "AssetRegistry", "SlateCore" });
    }
}
