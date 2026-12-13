#include "A3PlaytestSubsystem.h"

#include "Engine/GameViewportClient.h"
#include "Engine/LocalPlayer.h"
#include "Framework/Application/SlateApplication.h"
#include "Framework/Application/SlateUser.h"
#include "GameFramework/GameModeBase.h"
#include "GameFramework/PlayerController.h"
#include "HAL/PlatformMisc.h"
#include "Input/Events.h"
#include "InputKeyEventArgs.h"
#include "Layout/WidgetPath.h"
#include "Misc/App.h"
#include "Misc/CommandLine.h"
#include "Misc/FileHelper.h"
#include "Misc/Paths.h"
#include "Modules/ModuleManager.h"
#include "Policies/CondensedJsonPrintPolicy.h"
#include "Serialization/JsonSerializer.h"
#include "Slate/SceneViewport.h"
#include "UObject/StructOnScope.h"
#include "UnrealClient.h"
#include "Widgets/Input/SButton.h"
#include "Widgets/SViewport.h"
#include "Widgets/SWindow.h"

IMPLEMENT_MODULE(FDefaultModuleImpl, A3GamePlaytest)

namespace
{
using FJson = TSharedPtr<FJsonObject>;

bool IsPointerAction(const FString& Kind)
{
    return Kind == TEXT("mouse_move") || Kind == TEXT("mouse_click") ||
        Kind == TEXT("mouse_down") || Kind == TEXT("mouse_up") ||
        Kind == TEXT("mouse_hold") || Kind == TEXT("mouse_drag");
}

FKey MouseButtonKey(const FString& Button)
{
    const FString Lower = Button.ToLower();
    if (Lower == TEXT("right") || Lower == TEXT("rmb"))
    {
        return EKeys::RightMouseButton;
    }
    if (Lower == TEXT("middle") || Lower == TEXT("mmb"))
    {
        return EKeys::MiddleMouseButton;
    }
    return EKeys::LeftMouseButton;
}

FJson Parse(const FString& Text)
{
    FJson Object;
    FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(Text), Object);
    return Object.IsValid() ? Object : MakeShared<FJsonObject>();
}

bool Save(const FJson& Object, const FString& Path)
{
    FString Text;
    return FJsonSerializer::Serialize(Object.ToSharedRef(), TJsonWriterFactory<>::Create(&Text)) &&
        FFileHelper::SaveStringToFile(Text, *Path, FFileHelper::EEncodingOptions::ForceUTF8WithoutBOM);
}

// Optional game-owned hooks. Check reflection signatures before ProcessEvent.
FJson GameHook(UWorld* World, FName Name, const FString* Request = nullptr)
{
    AGameModeBase* Mode = World->GetAuthGameMode();
    UFunction* Function = Mode ? Mode->FindFunction(Name) : nullptr;
    const auto* Result = Function ? CastField<FStrProperty>(Function->GetReturnProperty()) : nullptr;
    if (!Result || Function->NumParms != (Request ? 2 : 1))
    {
        return MakeShared<FJsonObject>();
    }
    FStructOnScope Args(Function);
    if (Request)
    {
        for (TFieldIterator<FProperty> It(Function); It; ++It)
        {
            if (!It->HasAnyPropertyFlags(CPF_Parm) || It->HasAnyPropertyFlags(CPF_ReturnParm))
            {
                continue;
            }
            const auto* Arg = CastField<FStrProperty>(*It);
            if (!Arg || (Arg->HasAnyPropertyFlags(CPF_OutParm) && !Arg->HasAnyPropertyFlags(CPF_ConstParm)))
            {
                return MakeShared<FJsonObject>();
            }
            Arg->SetPropertyValue_InContainer(Args.GetStructMemory(), *Request);
        }
    }
    Mode->ProcessEvent(Function, Args.GetStructMemory());
    return Parse(Result->GetPropertyValue_InContainer(Args.GetStructMemory()));
}
}

void UA3PlaytestSubsystem::Initialize(FSubsystemCollectionBase& Collection)
{
    Super::Initialize(Collection);
    bActive = FParse::Value(FCommandLine::Get(), TEXT("-A3PlaytestRequest="), RequestFile);
}

bool UA3PlaytestSubsystem::ReadRequest()
{
    Output = FPaths::GetPath(RequestFile);
    Report = MakeShared<FJsonObject>();
    FString Text;
    if (!FFileHelper::LoadFileToString(Text, *RequestFile))
    {
        Finish(TEXT("execution_error"), TEXT("Could not read the playtest request"));
        return false;
    }
    const FJson Request = Parse(Text);
    const FJson* InitialObject;
    const TArray<TSharedPtr<FJsonValue>>* Plan;
    if (!Request->TryGetNumberField(TEXT("fps"), Fps) || Fps <= 0 ||
        !Request->TryGetNumberField(TEXT("target_frames"), TargetFrames) || TargetFrames <= 0 ||
        !Request->TryGetObjectField(TEXT("initial_state"), InitialObject) ||
        !Request->TryGetArrayField(TEXT("actions"), Plan))
    {
        Finish(TEXT("rejected"), TEXT("Invalid playtest request"));
        return false;
    }
    Initial = *InitialObject;
    for (const auto& Row : *Plan)
    {
        const FJson& Action = Row->AsObject();
        FAction Entry;
        if (!Action->TryGetStringField(TEXT("kind"), Entry.Kind) || Entry.Kind.IsEmpty())
        {
            Entry.Kind = TEXT("key");
        }
        Entry.Start = Action->GetIntegerField(TEXT("start"));
        Entry.Release = Action->GetIntegerField(TEXT("release"));
        if (IsPointerAction(Entry.Kind))
        {
            if (!Action->TryGetNumberField(TEXT("x"), Entry.X))
            {
                Entry.X = 0.5;
            }
            if (!Action->TryGetNumberField(TEXT("y"), Entry.Y))
            {
                Entry.Y = 0.5;
            }
            if (!Action->TryGetNumberField(TEXT("to_x"), Entry.ToX))
            {
                Entry.ToX = Entry.X;
            }
            if (!Action->TryGetNumberField(TEXT("to_y"), Entry.ToY))
            {
                Entry.ToY = Entry.Y;
            }
            if (!Action->TryGetStringField(TEXT("button"), Entry.Button) || Entry.Button.IsEmpty())
            {
                Entry.Button = TEXT("left");
            }
            if (Entry.X < 0.0 || Entry.X > 1.0 || Entry.Y < 0.0 || Entry.Y > 1.0 ||
                Entry.ToX < 0.0 || Entry.ToX > 1.0 || Entry.ToY < 0.0 || Entry.ToY > 1.0)
            {
                Finish(TEXT("rejected"), TEXT("Mouse coordinates must be within [0, 1]"));
                return false;
            }
            Actions.Add(Entry);
            continue;
        }
        FString Name;
        Action->TryGetStringField(TEXT("key"), Name);
        const FKey Key(*Name);
        if (!Name.IsEmpty() && (!Key.IsValid() || Key.IsAnalog()))
        {
            Finish(TEXT("rejected"), FString::Printf(TEXT("Unsupported digital UE key: %s"), *Name));
            return false;
        }
        Entry.Key = Key;
        Actions.Add(Entry);
    }
    return true;
}

bool UA3PlaytestSubsystem::DoesSupportWorldType(EWorldType::Type WorldType) const
{
    return WorldType == EWorldType::Game;
}

bool UA3PlaytestSubsystem::IsTickable() const
{
    return bActive && Super::IsTickable();
}

TStatId UA3PlaytestSubsystem::GetStatId() const
{
    RETURN_QUICK_DECLARE_CYCLE_STAT(UA3PlaytestSubsystem, STATGROUP_Tickables);
}

void UA3PlaytestSubsystem::Deinitialize()
{
    if (bActive && bClockChanged)
    {
        Finish(TEXT("execution_error"), TEXT("The game world ended before the take finished"));
    }
    CloseSlateVirtualUser();
    if (bClockChanged)
    {
        FApp::SetUseFixedTimeStep(bOldFixed);
        FApp::SetFixedDeltaTime(OldFixedDelta);
    }
    Super::Deinitialize();
}

void UA3PlaytestSubsystem::CloseSlateVirtualUser()
{
    if (FSlateApplication::IsInitialized() && NativeSlateUser != INDEX_NONE)
    {
        FSlateApplication& Slate = FSlateApplication::Get();
        if (TSharedPtr<FSlateUser> User = Slate.GetUser(NativeSlateUser))
        {
            User->ReleaseAllCapture();
            SlateHeldButtons.Empty();
            FPointerEvent Leave(NativeSlateUser, 0, LastSlatePointer, LastSlatePointer,
                                SlateHeldButtons, FKey(), 0.0f, FModifierKeysState());
            Slate.RoutePointerMoveEvent(FWidgetPath(), Leave, false);
        }
        NativeSlateUserHandle.Reset();
    }
    NativeSlateUser = INDEX_NONE;
    SlateHeldButtons.Empty();
}

bool UA3PlaytestSubsystem::SendKey(const FKey& Key, bool bPressed, int32 Index)
{
    UGameViewportClient* Viewport = GetWorld()->GetGameViewport();
    const APlayerController* Controller = GetWorld()->GetFirstPlayerController();
    const ULocalPlayer* Player = Controller ? Controller->GetLocalPlayer() : nullptr;
    if (!Viewport || !Viewport->Viewport || !Player)
    {
        return false;
    }
    const bool bHandled = Viewport->InputKey(FInputKeyEventArgs(
        Viewport->Viewport, Player->GetControllerId(), Key, bPressed ? IE_Pressed : IE_Released,
        bPressed ? 1.f : 0.f, false));
    const FJson Event = MakeShared<FJsonObject>();
    Event->SetNumberField(TEXT("plan_index"), Index);
    Event->SetNumberField(TEXT("frame"), Frame);
    Event->SetNumberField(TEXT("time_seconds"), static_cast<double>(Frame) / Fps);
    Event->SetStringField(TEXT("key"), Key.GetFName().ToString());
    Event->SetStringField(TEXT("phase"), bPressed ? TEXT("down") : TEXT("up"));
    Event->SetBoolField(TEXT("handled"), bHandled);
    InputTrace.Add(MakeShared<FJsonValueObject>(Event));
    FString Line;
    FJsonSerializer::Serialize(Event.ToSharedRef(), TJsonWriterFactory<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>::Create(&Line));
    return FFileHelper::SaveStringToFile(Line + TEXT("\n"), *FPaths::Combine(Output, TEXT("actions.jsonl")),
        FFileHelper::EEncodingOptions::ForceUTF8WithoutBOM, &IFileManager::Get(), FILEWRITE_Append);
}

bool UA3PlaytestSubsystem::SendPointer(const FString& Phase, double X, double Y, const FString& Button, int32 Index)
{
    UGameViewportClient* ViewportClient = GetWorld()->GetGameViewport();
    FSceneViewport* SceneViewport = ViewportClient ? ViewportClient->GetGameViewport() : nullptr;
    TSharedPtr<SViewport> ViewportWidget = ViewportClient ? ViewportClient->GetGameViewportWidget() : nullptr;
    const APlayerController* Controller = GetWorld()->GetFirstPlayerController();
    const ULocalPlayer* Player = Controller ? Controller->GetLocalPlayer() : nullptr;
    if (!ViewportClient || !ViewportClient->Viewport || !SceneViewport || !ViewportWidget.IsValid() || !Player)
    {
        return false;
    }
    const double ClampedX = FMath::Clamp(X, 0.0, 1.0);
    const double ClampedY = FMath::Clamp(Y, 0.0, 1.0);
    const FGeometry& Geometry = ViewportWidget->GetCachedGeometry();
    const FVector2D Origin = Geometry.LocalToAbsolute(FVector2D::ZeroVector);
    const FVector2D End = Geometry.LocalToAbsolute(Geometry.GetLocalSize());
    const FVector2D Size = End - Origin;
    const FVector2D ScreenPos = (Size.X > 1.0 && Size.Y > 1.0)
        ? (Origin + FVector2D(ClampedX * (Size.X - 1.0), ClampedY * (Size.Y - 1.0)))
        : Geometry.LocalToAbsolute(FVector2D(ClampedX * Geometry.GetLocalSize().X, ClampedY * Geometry.GetLocalSize().Y));
    const FVector2D LastPos = (LastPointer.X >= 0.0 && LastPointer.Y >= 0.0) ? LastPointer : ScreenPos;
    const FIntPoint ViewportSize = ViewportClient->Viewport->GetSizeXY();
    const int32 PixelX = FMath::Clamp(FMath::RoundToInt(ClampedX * FMath::Max(1, ViewportSize.X - 1)), 0, FMath::Max(0, ViewportSize.X - 1));
    const int32 PixelY = FMath::Clamp(FMath::RoundToInt(ClampedY * FMath::Max(1, ViewportSize.Y - 1)), 0, FMath::Max(0, ViewportSize.Y - 1));
    ViewportClient->Viewport->SetMouse(PixelX, PixelY);
    const FKey ButtonKey = MouseButtonKey(Button);
    bool bHandled = false;
    FString Route = TEXT("viewport_move");
    if (Phase == TEXT("move") || Phase == TEXT("drag"))
    {
        FPointerEvent MoveEvent(0, 0, ScreenPos, LastPos, HeldButtons, FKey(), 0.0f, FModifierKeysState());
        bHandled = SceneViewport->OnMouseMove(Geometry, MoveEvent).IsEventHandled();
    }
    else
    {
        const bool bPressed = (Phase == TEXT("down"));
        FPointerEvent MoveEvent(0, 0, ScreenPos, LastPos, HeldButtons, FKey(), 0.0f, FModifierKeysState());
        SceneViewport->OnMouseMove(Geometry, MoveEvent);
        if (bPressed)
        {
            HeldButtons.Add(ButtonKey);
        }
        else
        {
            HeldButtons.Remove(ButtonKey);
        }
        bool bSlateButton = false;
        TSharedPtr<SWindow> Window = ViewportClient->GetWindow();
        if (!Window.IsValid() && FSlateApplication::IsInitialized())
        {
            Window = FSlateApplication::Get().FindWidgetWindow(ViewportWidget.ToSharedRef());
        }
        if (FSlateApplication::IsInitialized() && Window.IsValid() && ButtonKey == EKeys::LeftMouseButton)
        {
            FSlateApplication& Slate = FSlateApplication::Get();
            const FSlateRect ClientRect = Window->GetClientRectInScreen();
            const FVector2D ClientPos(
                ClientRect.Left + ClampedX * FMath::Max(1.0f, ClientRect.Right - ClientRect.Left - 1.0f),
                ClientRect.Top + ClampedY * FMath::Max(1.0f, ClientRect.Bottom - ClientRect.Top - 1.0f));
            FVector2D SlatePos = ScreenPos;
            TArray<TSharedRef<SWindow>> Windows;
            Windows.Add(Window.ToSharedRef());
            auto ExtractButton = [](const FWidgetPath& Path) -> TSharedPtr<SWidget>
            {
                if (!Path.IsValid())
                {
                    return nullptr;
                }
                for (int32 WidgetIdx = Path.Widgets.Num() - 1; WidgetIdx >= 0; --WidgetIdx)
                {
                    if (Path.Widgets[WidgetIdx].Widget->GetType() == FName(TEXT("SButton")))
                    {
                        return Path.Widgets[WidgetIdx].Widget;
                    }
                }
                return nullptr;
            };
            FWidgetPath Hit = Slate.LocateWindowUnderMouse(SlatePos, Windows, false, 0);
            TSharedPtr<SWidget> HitButton = ExtractButton(Hit);
            if (!HitButton.IsValid() && !ClientPos.Equals(ScreenPos, 1.0))
            {
                FWidgetPath ClientHit = Slate.LocateWindowUnderMouse(ClientPos, Windows, false, 0);
                if (TSharedPtr<SWidget> Found = ExtractButton(ClientHit))
                {
                    Hit = ClientHit;
                    HitButton = Found;
                    SlatePos = ClientPos;
                }
            }
            if (!HitButton.IsValid())
            {
                // Fallback for -game / offscreen viewport overlays when FHittestGrid
                // misses AddViewportWidgetForPlayer widgets: walk live arranged
                // children in reverse Z-order and construct the FWidgetPath directly.
                TArray<FArrangedWidget> PathStack;
                TArray<FArrangedWidget> MatchedPath;
                TSharedPtr<SWidget> MatchedButton;
                FVector2D MatchedPos = SlatePos;
                int32 TotalButtonsSeen = 0;
                FString FirstButtonGeom;
                TFunction<bool(const TSharedRef<SWidget>&)> WalkTree;
                WalkTree = [&](const TSharedRef<SWidget>& Current) -> bool
                {
                    const EVisibility Vis = Current->GetVisibility();
                    if (!Vis.IsVisible())
                    {
                        return false;
                    }
                    const FGeometry& Geom = Current->GetCachedGeometry();
                    PathStack.Add(FArrangedWidget(Current, Geom));
                    if (Current->GetType() == FName(TEXT("SButton")))
                    {
                        ++TotalButtonsSeen;
                        if (FirstButtonGeom.IsEmpty())
                        {
                            const FSlateRect Rect = Geom.GetLayoutBoundingRect();
                            FirstButtonGeom = FString::Printf(TEXT("[%.1f,%.1f]-[%.1f,%.1f] enabled=%d vis=%d"),
                                Rect.Left, Rect.Top, Rect.Right, Rect.Bottom, Current->IsEnabled() ? 1 : 0, Vis.IsHitTestVisible() ? 1 : 0);
                        }
                        if (Current->IsEnabled() && Vis.IsHitTestVisible())
                        {
                            if (Geom.IsUnderLocation(ScreenPos))
                            {
                                MatchedButton = Current;
                                MatchedPath = PathStack;
                                MatchedPos = ScreenPos;
                                return true;
                            }
                            if (Geom.IsUnderLocation(ClientPos))
                            {
                                MatchedButton = Current;
                                MatchedPath = PathStack;
                                MatchedPos = ClientPos;
                                return true;
                            }
                        }
                    }
                    if (Vis.AreChildrenHitTestVisible())
                    {
                        if (FChildren* Children = Current->GetChildren())
                        {
                            for (int32 ChildIdx = Children->Num() - 1; ChildIdx >= 0; --ChildIdx)
                            {
                                if (WalkTree(Children->GetChildAt(ChildIdx)))
                                {
                                    return true;
                                }
                            }
                        }
                    }
                    PathStack.Pop();
                    return false;
                };
                if (WalkTree(Window.ToSharedRef()) && MatchedButton.IsValid() && MatchedPath.Num() > 0)
                {
                    FArrangedChildren Arranged(EVisibility::Visible);
                    for (const FArrangedWidget& Item : MatchedPath)
                    {
                        Arranged.AddWidget(Item);
                    }
                    Hit = FWidgetPath(Window.ToSharedRef(), Arranged);
                    HitButton = MatchedButton;
                    SlatePos = MatchedPos;
                }
                else if (bPressed)
                {
                    UE_LOG(LogTemp, Display,
                        TEXT("A3Playtest Slate miss: ScreenPos=(%.1f,%.1f) ClientPos=(%.1f,%.1f) ClientRect=[%.1f,%.1f]-[%.1f,%.1f] buttons_seen=%d first_btn=%s"),
                        ScreenPos.X, ScreenPos.Y, ClientPos.X, ClientPos.Y,
                        ClientRect.Left, ClientRect.Top, ClientRect.Right, ClientRect.Bottom,
                        TotalButtonsSeen, *FirstButtonGeom);
                }
            }
            if (HitButton.IsValid() && HitButton->IsEnabled())
            {
                if (NativeSlateUser == INDEX_NONE)
                {
                    TSet<int32> ExistingUsers;
                    Slate.ForEachUser([&](FSlateUser& Existing) { ExistingUsers.Add(Existing.GetUserIndex()); }, true);
                    for (int32 Candidate = 64; Candidate < 128; ++Candidate)
                    {
                        TSharedPtr<FSlateVirtualUserHandle> Handle = Slate.FindOrCreateVirtualUser(Candidate);
                        if (!Handle.IsValid() || ExistingUsers.Contains(Handle->GetUserIndex()))
                        {
                            continue;
                        }
                        NativeSlateUser = Handle->GetUserIndex();
                        NativeSlateUserHandle = Handle;
                        break;
                    }
                }
                if (NativeSlateUser != INDEX_NONE)
                {
                    bSlateButton = true;
                    const FVector2D LastSlate = (LastSlatePointer.X >= 0.0 && LastSlatePointer.Y >= 0.0) ? LastSlatePointer : SlatePos;
                    FPointerEvent SMove(NativeSlateUser, 0, SlatePos, LastSlate, SlateHeldButtons, FKey(), 0.0f, FModifierKeysState());
                    Slate.RoutePointerMoveEvent(Hit, SMove, false);
                    LastSlatePointer = SlatePos;
                    if (bPressed)
                    {
                        SlateHeldButtons.Add(ButtonKey);
                    }
                    else
                    {
                        SlateHeldButtons.Remove(ButtonKey);
                    }
                    FPointerEvent ButtonEvent(NativeSlateUser, 0, SlatePos, SlatePos, SlateHeldButtons, ButtonKey, 0.0f, FModifierKeysState());
                    const FReply Reply = bPressed
                        ? Slate.RoutePointerDownEvent(Hit, ButtonEvent)
                        : Slate.RoutePointerUpEvent(Hit, ButtonEvent);
                    bHandled = Reply.IsEventHandled();
                    Route = bHandled ? TEXT("slate_button") : TEXT("slate_button_unhandled");
                }
            }
        }
        if (!bSlateButton)
        {
            Route = TEXT("viewport_input_key");
            bHandled = ViewportClient->InputKey(FInputKeyEventArgs(
                ViewportClient->Viewport, Player->GetControllerId(), ButtonKey,
                bPressed ? IE_Pressed : IE_Released, bPressed ? 1.f : 0.f, false)) || bHandled;
        }
    }
    LastPointer = ScreenPos;
    const FJson Event = MakeShared<FJsonObject>();
    Event->SetNumberField(TEXT("plan_index"), Index);
    Event->SetNumberField(TEXT("frame"), Frame);
    Event->SetNumberField(TEXT("time_seconds"), static_cast<double>(Frame) / Fps);
    Event->SetStringField(TEXT("device"), TEXT("mouse"));
    Event->SetStringField(TEXT("phase"), Phase);
    Event->SetStringField(TEXT("button"), Button);
    Event->SetStringField(TEXT("route"), Route);
    Event->SetNumberField(TEXT("x"), ClampedX);
    Event->SetNumberField(TEXT("y"), ClampedY);
    Event->SetBoolField(TEXT("handled"), bHandled);
    InputTrace.Add(MakeShared<FJsonValueObject>(Event));
    FString Line;
    FJsonSerializer::Serialize(Event.ToSharedRef(), TJsonWriterFactory<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>::Create(&Line));
    return FFileHelper::SaveStringToFile(Line + TEXT("\n"), *FPaths::Combine(Output, TEXT("actions.jsonl")),
        FFileHelper::EEncodingOptions::ForceUTF8WithoutBOM, &IFileManager::Get(), FILEWRITE_Append);
}

void UA3PlaytestSubsystem::Capture()
{
    // Capture the game's Slate window so the evidence includes its HUD.
    PendingFrame = FPaths::Combine(Output, TEXT("frames"), FString::Printf(TEXT("f%06d.png"), Frame));
    FScreenshotRequest::RequestScreenshot(PendingFrame, true, false);
}

void UA3PlaytestSubsystem::Finish(const FString& Status, const FString& Error)
{
    bActive = false;
    HeldKey = FKey();
    HeldButtons.Empty();
    CloseSlateVirtualUser();
    Report->SetStringField(TEXT("status"), Status);
    Report->SetStringField(TEXT("error"), Error);
    Report->SetArrayField(TEXT("executed_actions"), InputTrace);
    Save(Report, FPaths::Combine(Output, TEXT("_engine_report.json")));
    FPlatformMisc::RequestExit(false);
}

void UA3PlaytestSubsystem::Tick(float DeltaTime)
{
    Super::Tick(DeltaTime);
    UWorld* World = GetWorld();
    UGameViewportClient* Viewport = World->GetGameViewport();
    if (!World->HasBegunPlay() || !World->GetFirstPlayerController() || !Viewport ||
        !Viewport->Viewport || Viewport->Viewport->GetSizeXY().GetMin() < 2)
    {
        return;
    }
    if (!bViewportSeen)
    {
        // Let the first viewport draw finish before preparing the initial frame.
        bViewportSeen = true;
        return;
    }
    if (!bClockChanged)
    {
        // Standalone creates a transient world before loading the map. Claim
        // the take only when an actual game viewport is ready to record.
        static bool bClaimedRequest = false;
        if (bClaimedRequest)
        {
            bActive = false;
            return;
        }
        bClaimedRequest = true;
        if (!ReadRequest())
        {
            return;
        }
        bOldFixed = FApp::UseFixedTimeStep();
        OldFixedDelta = FApp::GetFixedDeltaTime();
        FApp::SetFixedDeltaTime(1.0 / Fps);
        FApp::SetUseFixedTimeStep(true);
        bClockChanged = true;
        if (Initial->Values.Num())
        {
            FString Text;
            FJsonSerializer::Serialize(Initial.ToSharedRef(), TJsonWriterFactory<>::Create(&Text));
            Report->SetObjectField(TEXT("initial_state_applied"), GameHook(World, TEXT("ApplyTestState"), &Text));
        }
        Report->SetObjectField(TEXT("initial_observed_state"), GameHook(World, TEXT("GetStateSnapshot")));
        Capture();
        return;
    }
    if (FScreenshotRequest::IsScreenshotRequested())
    {
        return;
    }
    if (IFileManager::Get().FileSize(*PendingFrame) <= 0)
    {
        Finish(TEXT("execution_error"), TEXT("Engine did not write the requested viewport frame"));
        return;
    }
    if (Frame == TargetFrames)
    {
        Report->SetObjectField(TEXT("observed_state"), GameHook(World, TEXT("GetStateSnapshot")));
        Report->SetNumberField(TEXT("frames"), Frame + 1);
        Finish(TEXT("completed"));
        return;
    }
    if (Actions.IsValidIndex(ActionIndex))
    {
        const FAction& Action = Actions[ActionIndex];
        if (IsPointerAction(Action.Kind))
        {
            if (Action.Kind == TEXT("mouse_move") || Action.Kind == TEXT("mouse_down") || Action.Kind == TEXT("mouse_up"))
            {
                if (Frame == Action.Start)
                {
                    const FString Phase = (Action.Kind == TEXT("mouse_move")) ? TEXT("move")
                        : (Action.Kind == TEXT("mouse_down") ? TEXT("down") : TEXT("up"));
                    if (!SendPointer(Phase, Action.X, Action.Y, Action.Button, ActionIndex))
                    {
                        Finish(TEXT("execution_error"), TEXT("Could not dispatch or record pointer input"));
                        return;
                    }
                }
                if (Frame == Action.Release)
                {
                    ++ActionIndex;
                }
            }
            else if (Action.Kind == TEXT("mouse_click") || Action.Kind == TEXT("mouse_hold"))
            {
                if (Frame == Action.Start)
                {
                    if (!SendPointer(TEXT("down"), Action.X, Action.Y, Action.Button, ActionIndex))
                    {
                        Finish(TEXT("execution_error"), TEXT("Could not dispatch or record pointer press"));
                        return;
                    }
                }
                if (Frame == Action.Release)
                {
                    if (!SendPointer(TEXT("up"), Action.X, Action.Y, Action.Button, ActionIndex))
                    {
                        Finish(TEXT("execution_error"), TEXT("Could not dispatch or record pointer release"));
                        return;
                    }
                    ++ActionIndex;
                }
            }
            else if (Action.Kind == TEXT("mouse_drag"))
            {
                if (Frame == Action.Start)
                {
                    if (!SendPointer(TEXT("down"), Action.X, Action.Y, Action.Button, ActionIndex))
                    {
                        Finish(TEXT("execution_error"), TEXT("Could not dispatch or record drag start"));
                        return;
                    }
                }
                else if (Frame > Action.Start && Frame < Action.Release)
                {
                    const double Alpha = static_cast<double>(Frame - Action.Start) / static_cast<double>(FMath::Max(1, Action.Release - Action.Start));
                    const double CurX = FMath::Lerp(Action.X, Action.ToX, Alpha);
                    const double CurY = FMath::Lerp(Action.Y, Action.ToY, Alpha);
                    if (!SendPointer(TEXT("drag"), CurX, CurY, Action.Button, ActionIndex))
                    {
                        Finish(TEXT("execution_error"), TEXT("Could not dispatch or record drag move"));
                        return;
                    }
                }
                if (Frame == Action.Release)
                {
                    if (!SendPointer(TEXT("up"), Action.ToX, Action.ToY, Action.Button, ActionIndex))
                    {
                        Finish(TEXT("execution_error"), TEXT("Could not dispatch or record drag release"));
                        return;
                    }
                    ++ActionIndex;
                }
            }
        }
        else
        {
            if (Frame == Action.Start && Action.Key.IsValid())
            {
                if (!SendKey(Action.Key, true, ActionIndex))
                {
                    Finish(TEXT("execution_error"), TEXT("Could not dispatch or record player input"));
                    return;
                }
                HeldKey = Action.Key;
            }
            if (Frame == Action.Release)
            {
                if (HeldKey.IsValid() && !SendKey(HeldKey, false, ActionIndex))
                {
                    Finish(TEXT("execution_error"), TEXT("Could not dispatch or record player input release"));
                    return;
                }
                HeldKey = FKey();
                ++ActionIndex;
            }
        }
    }
    ++Frame;
    Capture();
}
