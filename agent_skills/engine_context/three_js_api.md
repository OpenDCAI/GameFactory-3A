# Three.js 原生接口与可选 Adapter Client

## 版本

查项目安装版本：`npm ls three`；运行时 `THREE.REVISION`。仓库脚手架声明 `three@^0.170.0`，实际安装由 lockfile 决定。核心包与 addon loader 要使用同一版本。

- r152 起颜色纹理使用 `texture.colorSpace = THREE.SRGBColorSpace`；旧项目可能使用已移除的 `texture.encoding` / `THREE.sRGBEncoding`。
- GLTF 用 `GLTFLoader`（`three/addons/loaders/GLTFLoader.js`）；Draco 压缩 GLTF 还需 `DRACOLoader`。
- `public/` 是 Vite 静态文件目录，浏览器 URL 不包含 `public`；部署到子路径时尊重 Vite `base`。
- Node 要求由安装的 Vite 主版本决定，查 `node_modules/vite/package.json` 的 `engines.node`，不要套用模板声明以外的版本假设。

## 引擎原生函数与命令

| 功能 | 原生入口 / API | 使用要点 |
|---|---|---|
| 创建工程 | `npm create vite@<version> <dir>`；`npm install three` | 选用并固定脚手架和依赖版本 |
| 环境/版本 | `npm ls three vite`；`package.json` / lockfile；`THREE.REVISION` | 区分声明范围和实际安装版本 |
| 工程检查 | `npm run build`；项目 ESLint/TypeScript 命令 | package scripts 由项目配置 |
| 导入资源 | 复制到 `public/assets/`；`GLTFLoader.loadAsync(url)` | 文件复制和运行时解析是两步；URL 是 Web 路径 |
| 资产检索 | `import.meta.glob('/src/assets/**')`；public 资源用 manifest | Vite/浏览器不会自动枚举 public 目录 |
| 编译/测试 | `npm run build`；项目声明的 `npm test` | 测试命令由项目配置 |
| 打包/发布 | `vite build`；`vite preview` | 静态 Web 产物；部署位置和 base path 由配置决定 |
| 启动 | `npm run dev`；`npm run preview` | Node 服务进程提供网页；生产可部署静态文件 |
| 状态/停止 | Node server stdout；OS 进程查询/终止 | 服务生命周期由启动进程的工具管理 |
| 试玩/输入 | Playwright / 浏览器测试 runner；浏览器键盘和指针事件 | 浏览器合成事件与 OS 物理输入不同；状态断言需游戏提供观测点 |
| 日志 | 浏览器 console；Node server stdout/stderr | 测试报告由项目测试工具生成 |
| Three.js 运行时 | `scene.add()`；`texture.colorSpace`；`AnimationMixer` | r152 起颜色纹理从 `encoding` 迁至 `colorSpace`；动画片段来自 `gltf.animations` |

常见资源入口：模型/动画 `GLTFLoader`，贴图 `TextureLoader`，音频 `AudioLoader`，字体 `FontLoader`，JSON/文本 `fetch()` 或 `FileLoader`，视频用 HTML `video` 元素和 `VideoTexture`。 Three.js 提供加载器，不负责把文件导入成 Editor 资产。

官方参考：[Migration Guide](https://github.com/mrdoob/three.js/wiki/Migration-Guide) · [GLTFLoader](https://threejs.org/docs/pages/GLTFLoader.html) · [Vite public directory](https://vite.dev/guide/assets.html#the-public-directory) · [Vite CLI](https://vite.dev/guide/cli.html)

## 可选：Python Adapter Client

工程外使用 `from engine_adapters.three_js import ThreeClient`。网页游戏用 Three.js 原生 JavaScript，不依赖该 Python 包。

| 模块 | 方法 | 用途与主要参数 |
|---|---|---|
| `project` | `create(template="native"|"framework")`；`info(check_runtime=False)`；`validate(checks=None, fix=False)` | Vite 项目；info 分开报告声明和安装版本 |
| `assets` | `import_assets(sources)`；`list(kind=None)` | 文件复制到静态资源目录并登记，返回 URL；不是运行时 loader |
| `build` | `compile(run_tests=False)`；`package(out="", smoke_test=False)` | compile 走项目 Vite 检查；只支持 Web 输出 |
| `runtime` | `launch(mode="dev_server"|"preview"|"web")`；`status(handle)`；`stop(handle)` | `web` 是 preview 别名；preview 使用 `engine_options.build_path` |
| `playtest` | `run(plan)`；`logs(handle, level="all")` | Playwright 输入与录制；断言基于游戏提供的状态入口 |

调用形态：`with ThreeClient("/abs/Game") as c:`。新工程声明 Playwright 开发依赖；[自动试玩](playtest.md) 前还需可用的 Chromium，已有工程自行检查依赖。
