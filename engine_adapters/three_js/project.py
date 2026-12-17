"""Create a minimal Vite + Three.js project and install its dependencies."""

import json
import re
from pathlib import Path

from ..common import shared
from ..common.shared import install_runtime

_PACKAGE = {
    "name": "a3game-project",
    "private": True,
    "version": "0.1.0",
    "type": "module",
    "scripts": {"dev": "vite", "build": "vite build", "preview": "vite preview"},
    "devDependencies": {"vite": "^5.0.0"},
    "dependencies": {"three": "^0.170.0"},
}
_INDEX = """<!doctype html>
<html lang="en">
  <head><meta charset="utf-8" /><title>{name}</title></head>
  <body style="margin:0"><div id="app"></div>
    <script type="module" src="/src/main.js"></script>
  </body>
</html>
"""
# The recorder drives this object: it calls host.tick(dt) to advance a fixed
# clock and host.renderer.render(scene, camera) to draw a frame. Exposing them
# here is what makes a take reproducible without a real requestAnimationFrame.
_MAIN = """import * as THREE from 'three';

const container = document.getElementById('app');
const renderer = new THREE.WebGLRenderer({ antialias: true });
renderer.setSize(window.innerWidth, window.innerHeight);
container.appendChild(renderer.domElement);

const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(60, window.innerWidth / window.innerHeight, 0.1, 100);
camera.position.set(0, 2, 5);
scene.add(new THREE.AmbientLight(0xffffff, 0.6));
scene.add(new THREE.Mesh(
  new THREE.BoxGeometry(1, 1, 1),
  new THREE.MeshStandardMaterial({ color: 0x6a4cff }),
));

const actions = new Set();
const input = { keyBindings: { Space: 'attack' }, actionBindings: {} };
addEventListener('keydown', (event) => actions.add(event.code));
addEventListener('keyup', (event) => actions.delete(event.code));
addEventListener('blur', () => actions.clear());

let frames = 0;
const host = {
  options: { fixedTimeStep: 1 / 60, maxFrameDelta: 1, maxSubSteps: 512 },
  elapsedSeconds: 0,
  droppedSeconds: 0,
  container,
  renderer,
  scene,
  camera,
  // The recorder advances simulation by calling tick(dt) directly and then
  // compares elapsedSeconds with the ticks it requested. Accumulate every bit
  // of dt here; never clamp, or the two clocks disagree.
  tick(dt) { frames += 1; host.elapsedSeconds += dt; },
  stop() {},
  start() {},
};

globalThis.__A3GAME_GAME__ = {
  host,
  input,
  getState: () => ({ frames, actions: [...actions], elapsed: host.elapsedSeconds }),
};

let last = performance.now();
function loop(now) {
  // While a recorder is driving, it owns the clock: it calls tick() itself and
  // compares elapsedSeconds with the ticks it asked for. Advancing here too
  // would double-count simulation time and break determinism.
  if (globalThis.__A3GAME_RECORDING__) {
    requestAnimationFrame(loop);
    return;
  }
  const dt = Math.min((now - last) / 1000, host.options.maxFrameDelta);
  last = now;
  host.tick(dt);
  renderer.render(scene, camera);
  requestAnimationFrame(loop);
}
requestAnimationFrame(loop);
"""
_VITE = """import { defineConfig } from 'vite';

export default defineConfig({
  server: { host: '127.0.0.1', port: 5173 },
});
"""
_SAVE_RUNTIME = Path(__file__).with_name("saves") / "save_slots.js"
_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


def _project_name(root: Path, name: str) -> str:
    value = (name or root.name).strip().lower()
    if not _NAME.match(value):
        raise ValueError("Use letters, digits, underscores and hyphens, starting with a letter or digit")
    return value


def create_project(path: str, name: str = "", install_framework: bool = False,
                   install_dependencies: bool = True, timeout: float = 900, *, browser_testing=False) -> dict:
    """Create or adopt a Three.js project. Repeated calls only apply what is missing."""

    root = shared.project_root(path, "package.json", existing=False)
    name = _project_name(root, name)
    package = root / "package.json"
    created = False
    if not package.exists():
        for relative in ("src", "public/assets", "tests", ".a3game/reports"):
            (root / relative).mkdir(parents=True, exist_ok=True)
        manifest = {**_PACKAGE, "name": name}
        if browser_testing:
            manifest["devDependencies"] = {**_PACKAGE["devDependencies"], "playwright": "^1.49.0"}
        _write(package, json.dumps(manifest, indent=2) + "\n")
        _write(root / "index.html", _INDEX.format(name=name))
        _write(root / "src" / "main.js", _MAIN)
        _write(root / "vite.config.js", _VITE)
        _write(root / ".gitignore", "node_modules/\ndist/\n.a3game/reports/\n")
        created = True

    saves = (install_runtime(root, _SAVE_RUNTIME, "src/a3game/save_slots.js") if install_framework
             else {"status": "not_requested"})
    assets = (install_runtime(root, Path(__file__).with_name("assets") / "runtime.js", "src/a3game/assets.js")
              if install_framework else {"status": "not_requested"})
    vfx = (install_runtime(root, Path(__file__).with_name("vfx") / "vfx.js", "src/a3game/vfx.js")
           if install_framework else {"status": "not_requested"})
    if install_framework:
        vfx["presets"] = install_runtime(root, Path(__file__).with_name("vfx") / "vfx-kit.js",
                                         "src/a3game/vfx-kit.js")
    dependencies = {"status": "not_requested"}
    if install_dependencies:
        manager = shared.package_manager(root)
        required = ("three", "vite", "playwright") if browser_testing and created else ("three", "vite") if browser_testing else ("three",)
        if all((root / "node_modules" / item).is_dir() for item in required):
            dependencies = {"status": "already_installed", "manager": manager}
        else:
            evidence = shared.evidence_dir(root, "install")
            result = shared.execute([manager, "install"], cwd=root,
                                     log=evidence / "install.log", timeout=timeout)
            dependencies = {"status": "installed" if result["ok"] else "failed",
                            "manager": manager, "log": result["log"],
                            "diagnostics": result["diagnostics"]}
    return {"ok": True, "project": str(root), "created": created,
            "entry_point": str(root / "index.html"), "dependencies": dependencies,
            "save_runtime": saves, "asset_runtime": assets, "vfx_runtime": vfx}


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as handle:
        handle.write(text)
