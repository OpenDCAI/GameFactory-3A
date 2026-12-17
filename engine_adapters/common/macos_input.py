"""Shared real macOS keyboard and mouse edge transport via Quartz.

Quartz posts hardware key/mouse edges to the engine process without calling
game APIs. Nonprinting keys (Return, Escape, Tab) and sustained holds work
reliably, unlike AppleScript System Events.
"""

from __future__ import annotations

import time

KEYCODES = {
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9, "b": 11,
    "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21,
    "6": 22, "5": 23, "9": 25, "7": 26, "8": 28, "0": 29, "o": 31, "u": 32, "i": 34, "p": 35,
    "j": 38, "k": 40, "l": 37, "n": 45, "m": 46, "space": 49, "enter": 36, "return": 36,
    "escape": 53, "leftshift": 56, "shift": 56, "tab": 48,
    "left": 123, "right": 124, "down": 125, "up": 126,
    "left_arrow": 123, "right_arrow": 124, "down_arrow": 125, "up_arrow": 126,
}


def quartz_available() -> tuple[bool, str]:
    """Return whether Quartz event posting is importable and permitted."""
    try:
        import Quartz
    except Exception as exc:
        return False, f"Quartz unavailable ({type(exc).__name__}: {exc})"
    if hasattr(Quartz, "CGPreflightPostEventAccess") and not Quartz.CGPreflightPostEventAccess():
        return False, "macOS Accessibility/PostEvent permission unavailable"
    return True, ""


def warmup_quartz() -> None:
    """Prime PyObjC/CoreGraphics keyboard event creation without posting any input."""
    try:
        import Quartz

        Quartz.CGEventCreateKeyboardEvent(None, 0, False)
    except Exception:
        pass


def _mouse_button(button: str):
    import Quartz

    value = str(button).strip().lower()
    if value in {"left", "lmb"}:
        return Quartz.kCGMouseButtonLeft
    if value in {"right", "rmb"}:
        return Quartz.kCGMouseButtonRight
    if value in {"middle", "mmb"}:
        return Quartz.kCGMouseButtonCenter
    raise ValueError(f"unsupported mouse button: {button}")


def _window_bounds(process_id: int):
    """Find the largest visible on-screen window bounds owned by ``process_id``."""
    import Quartz

    windows = Quartz.CGWindowListCopyWindowInfo(
        Quartz.kCGWindowListOptionOnScreenOnly,
        Quartz.kCGNullWindowID,
    ) or []
    candidates = []
    for window in windows:
        if int(window.get(Quartz.kCGWindowOwnerPID, -1)) != int(process_id):
            continue
        bounds = window.get(Quartz.kCGWindowBounds) or {}
        try:
            x = float(bounds["X"])
            y = float(bounds["Y"])
            width = float(bounds["Width"])
            height = float(bounds["Height"])
        except (KeyError, TypeError, ValueError):
            continue
        if width > 1 and height > 1:
            candidates.append((x, y, width, height))
    if not candidates:
        return None
    return max(candidates, key=lambda item: item[2] * item[3])


def post_mouse_edge(
    process_id: int,
    x: float,
    y: float,
    button: str = "left",
    phase: str = "click",
    *,
    screen_rect=None,
    foreground: bool = False,
) -> tuple[bool, str]:
    """Post a normalized-coordinate mouse event to an existing process PID."""
    try:
        x = float(x)
        y = float(y)
    except (TypeError, ValueError):
        return False, "mouse coordinates must be numeric"
    if not 0.0 <= x <= 1.0 or not 0.0 <= y <= 1.0:
        return False, f"mouse coordinates out of range: {x}/{y}"
    if phase not in {"move", "drag", "down", "up", "click"}:
        return False, f"unsupported macOS mouse phase: {phase}"
    try:
        import Quartz

        if hasattr(Quartz, "CGPreflightPostEventAccess") and not Quartz.CGPreflightPostEventAccess():
            return False, "macOS input posting access unavailable"
        bounds = screen_rect if screen_rect is not None else _window_bounds(process_id)
        if bounds is None:
            return False, f"no visible window bounds found for process {process_id}"
        window_x, window_y, width, height = bounds
        point = Quartz.CGPoint(
            window_x + x * (width - 1),
            window_y + y * (height - 1),
        )
        mouse_button = _mouse_button(button)
        if mouse_button == Quartz.kCGMouseButtonLeft:
            down_type, up_type, drag_type = (
                Quartz.kCGEventLeftMouseDown,
                Quartz.kCGEventLeftMouseUp,
                Quartz.kCGEventLeftMouseDragged,
            )
        elif mouse_button == Quartz.kCGMouseButtonRight:
            down_type, up_type, drag_type = (
                Quartz.kCGEventRightMouseDown,
                Quartz.kCGEventRightMouseUp,
                Quartz.kCGEventRightMouseDragged,
            )
        else:
            down_type, up_type, drag_type = (
                Quartz.kCGEventOtherMouseDown,
                Quartz.kCGEventOtherMouseUp,
                Quartz.kCGEventOtherMouseDragged,
            )
        if phase == "move":
            event_types = [(Quartz.kCGEventMouseMoved, mouse_button)]
        elif phase == "drag":
            event_types = [(drag_type, mouse_button)]
        elif phase == "down":
            event_types = [(down_type, mouse_button)]
        elif phase == "up":
            event_types = [(up_type, mouse_button)]
        else:
            event_types = [(down_type, mouse_button), (up_type, mouse_button)]
        for event_type, event_button in event_types:
            event = Quartz.CGEventCreateMouseEvent(None, event_type, point, event_button)
            if event is None:
                return False, "CGEventCreateMouseEvent returned null"
            if phase in {"down", "up", "click"}:
                Quartz.CGEventSetIntegerValueField(event, Quartz.kCGMouseEventClickState, 1)
            if foreground:
                Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)
            else:
                Quartz.CGEventPostToPid(int(process_id), event)
            if phase == "click" and event_type == event_types[0][0]:
                time.sleep(0.08)
        return True, ""
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"


def post_key_edge(process_id: int, key: str, phase: str) -> tuple[bool, str]:
    """Post a keyboard down/up/tap edge to an existing process PID."""
    name = str(key).strip().lower()
    if name not in KEYCODES or phase not in {"down", "up", "tap"}:
        return False, f"unsupported macOS physical input: {key}/{phase}"
    try:
        import Quartz

        if hasattr(Quartz, "CGPreflightPostEventAccess") and not Quartz.CGPreflightPostEventAccess():
            return False, "macOS input posting access unavailable"
        for down in ([True, False] if phase == "tap" else [phase == "down"]):
            event = Quartz.CGEventCreateKeyboardEvent(None, KEYCODES[name], down)
            if event is None:
                return False, "CGEventCreateKeyboardEvent returned null"
            Quartz.CGEventPostToPid(int(process_id), event)
            if phase == "tap" and down:
                time.sleep(0.08)
        return True, ""
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"
