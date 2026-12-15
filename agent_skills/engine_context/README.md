# Simplified Engine Reference

Read files in this directory on demand. Each engine page is split into two independent sections:

1. **Native Engine APIs**: Functions, version differences, and constraints organized by project creation, asset import, build, run, and testing. Generated games use native engine code and do not import GameFactory adapters.
2. **Optional Adapter Client Reference**: Out-of-project Client methods for automation; not a game runtime dependency and not a replacement for native APIs.

Read `engine_overview.md` first, then read only the target engine page. Clients are the Python interface to the adapters; the MCP Server is another entry point for these out-of-project operations. See `engine_adapters/` at the repository root for the current implementation.

| Engine | Reference Page | Adapter Client |
|---|---|---|
| Unity | [unity3d_api.md](unity3d_api.md) | `UnityClient` |
| Unreal Engine | [ue5_api.md](ue5_api.md) | `UEClient` |
| Godot | [godot_api.md](godot_api.md) | `GodotClient` |
| Three.js | [three_js_api.md](three_js_api.md) | `ThreeClient` |
| Blender | [blender_api.md](blender_api.md) | `BlenderClient` |

A version marked "verified baseline" has been tested in this repository; "reference" indicates it should be re-verified on the target version. Asset import can optionally be delegated to a Client; the native approach typically places source files into the project first and invokes the engine's own import mechanism.
