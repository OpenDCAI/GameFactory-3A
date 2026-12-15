# Three.js Native APIs and Optional Adapter Client

## Versions

Check the installed version with `npm ls three` and at runtime via `THREE.REVISION`. The repository template declares `three@^0.170.0`; the exact version is determined by the lockfile. Core `three` and addon loaders must use the same version.

- Starting in r152, color textures use `texture.colorSpace = THREE.SRGBColorSpace`; older projects may reference the removed `texture.encoding` / `THREE.sRGBEncoding`.
- Load glTF/GLB assets with `GLTFLoader` (`three/addons/loaders/GLTFLoader.js`); Draco-compressed glTF also requires `DRACOLoader`.
- `public/` is Vite's static assets directory—browser URLs omit `public`; respect Vite's `base` setting when deploying to a subpath.
- Node.js requirements are determined by the installed Vite major version—check `engines.node` in `node_modules/vite/package.json` rather than assuming a fixed version.

## Native Engine Functions and Commands

| Capability | Native Entry Point / API | Notes |
|---|---|---|
| Create project | `npm create vite@<version> <dir>`; `npm install three` | Choose and pin scaffold and dependency versions |
| Environment / Version | `npm ls three vite`; `package.json` / lockfile; `THREE.REVISION` | Distinguish declared ranges from installed versions |
| Project check | `npm run build`; project ESLint/TypeScript commands | Package scripts are configured per project |
| Import assets | Copy to `public/assets/`; `GLTFLoader.loadAsync(url)` | File placement and runtime loading are two steps; URLs are web paths |
| Asset lookup | `import.meta.glob('/src/assets/**')`; manifest for `public/` assets | Vite/browsers do not auto-enumerate `public/` directories |
| Compile / Test | `npm run build`; project-defined `npm test` | Test commands are configured per project |
| Package / Publish | `vite build`; `vite preview` | Static web bundle; deployment target and `base` path come from config |
| Launch | `npm run dev`; `npm run preview` | Node server serves the app; production hosts static files |
| Status / Stop | Node server stdout; OS process query/termination | Server lifecycle is managed by the launcher tool |
| Playtest / Input | Playwright / browser test runner; browser keyboard & pointer events | Browser synthetic events differ from OS physical input; expose a game state hook for assertions |
| Logs | Browser console; Node server stdout/stderr | Test reports are produced by the project's test runner |
| Three.js Runtime | `scene.add()`; `texture.colorSpace`; `AnimationMixer` | Since r152, color textures use `colorSpace` instead of `encoding`; clips come from `gltf.animations` |

Common asset loaders: models/animations `GLTFLoader`, textures `TextureLoader`, audio `AudioLoader`, fonts `FontLoader`, JSON/text `fetch()` or `FileLoader`, video via HTML `<video>` + `VideoTexture`. Three.js provides runtime loaders rather than an editor asset import database.

Official references: [Migration Guide](https://github.com/mrdoob/three.js/wiki/Migration-Guide) · [GLTFLoader](https://threejs.org/docs/pages/GLTFLoader.html) · [Vite public directory](https://vite.dev/guide/assets.html#the-public-directory) · [Vite CLI](https://vite.dev/guide/cli.html)

## Optional: Python Adapter Client

Use `from engine_adapters.three_js import ThreeClient` outside the project. Web games use native Three.js JavaScript/TypeScript and do not depend on this Python package.

| Module | Methods | Purpose and Key Parameters |
|---|---|---|
| `project` | `create(template="native"|"framework")`; `info(check_runtime=False)`; `validate(checks=None, fix=False)` | Vite project; `info` reports declared and installed versions separately |
| `assets` | `import_assets(sources)`; `bind(...)`; `list(kind=None)` | Copies files into the static assets directory, registers them, and returns URLs (not a runtime loader) |
| `build` | `compile(run_tests=False)`; `package(out="", smoke_test=False)` | `compile` runs Vite build checks; web output only |
| `runtime` | `launch(mode="dev_server"|"preview"|"web")`; `status(handle)`; `stop(handle)` | `web` aliases `preview`; `preview` uses `engine_options.build_path` |
| `playtest` | `run(plan)`; `logs(handle, level="all")` | Playwright input and recording; assertions read the game's state hook |

Usage pattern: `with ThreeClient("/abs/Game") as c:`. New projects declare Playwright as a dev dependency; [automated playtesting](playtest.md) also requires an available Chromium binary. For existing projects, verify dependencies directly.
