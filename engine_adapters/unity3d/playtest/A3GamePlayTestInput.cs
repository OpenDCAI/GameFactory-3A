// Test-only virtual devices: queues keyboard and mouse states through Unity's normal Input System loop.
using System;
using System.IO;
using UnityEditor;
using UnityEngine;
#if ENABLE_INPUT_SYSTEM
using System.Collections.Generic;
using UnityEngine.InputSystem;
using UnityEngine.InputSystem.Controls;
using UnityEngine.InputSystem.LowLevel;
#endif

internal sealed class A3GamePlayTestInput : IDisposable
{
    public static A3GamePlayTestInput Open(string directory, Func<double> start)
    {
        string path = Path.Combine(directory, "_input_plan.json");
        if (!File.Exists(path)) return null;
#if ENABLE_INPUT_SYSTEM
        return new A3GamePlayTestInput(directory, start, JsonUtility.FromJson<Plan>(File.ReadAllText(path)));
#else
        throw new InvalidOperationException("input_system requires com.unity.inputsystem and Active Input Handling set to Input System Package or Both");
#endif
    }

#if ENABLE_INPUT_SYSTEM
    [Serializable]
    private sealed class Plan { public Step[] events; }
    [Serializable]
    private sealed class Step
    {
        public double t, observed_seconds;
        public string device, action, key, phase, button;
        public float x, y;
        public int plan_index;
        public bool ok;
    }

    private readonly Step[] steps;
    private readonly Keyboard keyboard;
    private readonly Mouse mouse;
    private readonly Func<double> start;
    private readonly string trace;
    private readonly HashSet<Key> pressed = new HashSet<Key>();
    private ushort mouseButtons;
    private Vector2 mousePos;
    private bool hasMousePos;
    private int index, pending;
    public bool Complete => index == steps.Length && pending == 0;

    private A3GamePlayTestInput(string directory, Func<double> start, Plan plan)
    {
        this.start = start;
        trace = Path.Combine(directory, "actions.jsonl");
        steps = plan.events ?? Array.Empty<Step>();
        bool needsKeyboard = false;
        bool needsMouse = false;
        foreach (var step in steps)
        {
            if (IsMouse(step))
            {
                needsMouse = true;
                ParseMouseButton(step.button);
            }
            else
            {
                needsKeyboard = true;
                ParseKey(step.key);
            }
        }
        if (needsKeyboard)
        {
            keyboard = InputSystem.AddDevice<Keyboard>();
            keyboard.MakeCurrent();
        }
        if (needsMouse)
        {
            mouse = InputSystem.AddDevice<Mouse>();
            mouse.MakeCurrent();
        }
        InputSystem.onBeforeUpdate += Queue;
        InputSystem.onAfterUpdate += Confirm;
    }

    private static bool IsMouse(Step step) =>
        string.Equals(step.device, "mouse", StringComparison.OrdinalIgnoreCase);

    private static Key ParseKey(string key)
    {
        if (string.IsNullOrEmpty(key))
            throw new ArgumentException("Missing Input System key");
        if (key.Length == 1 && char.IsDigit(key[0])) key = "Digit" + key;
        switch (key.ToLowerInvariant())
        {
            case "return": key = "Enter"; break;
            case "up": case "down": case "left": case "right": key += "Arrow"; break;
            case "shift": key = "LeftShift"; break;
        }
        if (!Enum.TryParse<Key>(key, true, out var value))
            throw new ArgumentException("Unsupported Input System key: " + key);
        return value;
    }

    private static MouseButton ParseMouseButton(string button)
    {
        switch ((button ?? "left").Trim().ToLowerInvariant())
        {
            case "": case "left": case "lmb": return MouseButton.Left;
            case "right": case "rmb": return MouseButton.Right;
            case "middle": case "mmb": return MouseButton.Middle;
            default: throw new ArgumentException("Unsupported Input System mouse button: " + button);
        }
    }

    private static ButtonControl MouseControl(Mouse device, MouseButton button)
    {
        switch (button)
        {
            case MouseButton.Right: return device.rightButton;
            case MouseButton.Middle: return device.middleButton;
            default: return device.leftButton;
        }
    }

    private static Vector2 ViewportToScreen(float x, float y)
    {
        float width = Mathf.Max(1, Screen.width - 1);
        float height = Mathf.Max(1, Screen.height - 1);
        return new Vector2(Mathf.Clamp01(x) * width, (1f - Mathf.Clamp01(y)) * height);
    }

    private void Queue()
    {
        if (InputState.currentUpdateType != InputUpdateType.Dynamic || start() < 0 || pending != 0 || Complete) return;
        var first = steps[index];
        if (EditorApplication.timeSinceStartup - start() < first.t) return;
        var changedKeys = new HashSet<Key>();
        var changedButtons = new HashSet<MouseButton>();
        bool keyboardDirty = false;
        bool mouseDirty = false;
        Vector2 prevPos = mousePos;
        while (index + pending < steps.Length)
        {
            var step = steps[index + pending];
            if (step.t != first.t) break;
            if (IsMouse(step))
            {
                var btn = ParseMouseButton(step.button);
                bool isButtonEdge = step.phase == "down" || step.phase == "up";
                if (isButtonEdge && !changedButtons.Add(btn)) break;
                Vector2 nextPos = ViewportToScreen(step.x, step.y);
                if (!hasMousePos)
                {
                    prevPos = nextPos;
                    hasMousePos = true;
                }
                mousePos = nextPos;
                if (step.phase == "down")
                    mouseButtons |= (ushort)(1 << (int)btn);
                else if (step.phase == "up")
                    mouseButtons &= (ushort)~(1 << (int)btn);
                mouseDirty = true;
                pending++;
            }
            else
            {
                var key = ParseKey(step.key);
                if (!changedKeys.Add(key)) break; // an up/down pair must span input updates
                if (step.phase == "down") pressed.Add(key); else pressed.Remove(key);
                keyboardDirty = true;
                pending++;
            }
        }
        if (keyboardDirty && keyboard != null)
        {
            var keys = new Key[pressed.Count];
            pressed.CopyTo(keys);
            InputSystem.QueueStateEvent(keyboard, new KeyboardState(keys));
        }
        if (mouseDirty && mouse != null)
        {
            var state = new MouseState
            {
                position = mousePos,
                delta = mousePos - prevPos,
                buttons = mouseButtons,
            };
            InputSystem.QueueStateEvent(mouse, state);
        }
    }

    private void Confirm()
    {
        if (pending == 0 || InputState.currentUpdateType != InputUpdateType.Dynamic) return;
        for (; pending > 0; pending--, index++)
        {
            var step = steps[index];
            step.observed_seconds = EditorApplication.timeSinceStartup - start();
            if (IsMouse(step))
            {
                if (step.phase == "down" || step.phase == "up")
                {
                    var ctrl = MouseControl(mouse, ParseMouseButton(step.button));
                    step.ok = ctrl.isPressed == (step.phase == "down");
                }
                else
                {
                    Vector2 expected = ViewportToScreen(step.x, step.y);
                    step.ok = (mouse.position.ReadValue() - expected).sqrMagnitude <= 4f;
                }
            }
            else
            {
                step.ok = keyboard[ParseKey(step.key)].isPressed == (step.phase == "down");
            }
            File.AppendAllText(trace, JsonUtility.ToJson(step) + "\n");
        }
    }

    public void Dispose()
    {
        InputSystem.onBeforeUpdate -= Queue;
        InputSystem.onAfterUpdate -= Confirm;
        if (keyboard != null && keyboard.added) InputSystem.RemoveDevice(keyboard);
        if (mouse != null && mouse.added) InputSystem.RemoveDevice(mouse);
    }
#else
    public bool Complete => false;
    public void Dispose() { }
#endif
}
