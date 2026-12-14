"""Run effect trees through the engine executors.

The executor code lives in ``engine_adapters/<engine>/vfx/effect_tree/``. The stage
projects, texture and mesh banks are binary and stay in a Hugging Face Dataset, pinned
in ``executor_catalog.json``. ``ExecutorRuntime.prepare()`` downloads them into a
runtime folder and lays the code of this checkout over it; ``render()`` then calls
the executor's own runner in that folder.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Mapping, Optional

_HERE = Path(__file__).resolve().parent
_REPO_ROOT = _HERE.parents[2]
CATALOG_PATH = _HERE / "executor_catalog.json"
MARKER = ".effect_tree_runtime.json"

#: Engine names follow the folder names under ``engine_adapters/``.
ENGINES = ("ue5", "godot", "unity3d")


def load_catalog(path: Path = CATALOG_PATH) -> dict:
    with open(path, encoding="utf-8") as fh:
        catalog = json.load(fh)
    unknown = set(catalog["engines"]) - set(ENGINES)
    if unknown:
        raise ValueError(f"{path.name}: unknown engines {sorted(unknown)}")
    return catalog


def default_preset(engine: str, catalog: Optional[dict] = None) -> Optional[str]:
    return (catalog or load_catalog())["engines"][_check_engine(engine)]["default_preset"]


def _check_engine(engine: str) -> str:
    if engine not in ENGINES:
        raise ValueError(f"unknown engine {engine!r}; expected one of {ENGINES}")
    return engine


def code_dir(engine: str) -> Path:
    return _REPO_ROOT / "engine_adapters" / _check_engine(engine) / "vfx" / "effect_tree"


class ExecutorRuntime:
    """Owns one runtime folder and the engine binaries; injected into ``GenVFXOperator``.

    Args:
        runtime_dir: Folder that holds ``executor_ue/``, ``executor_godot/`` and
            ``executor_unity/`` side by side. The engines write caches into it.
        engine_bins: ``{engine: path of the editor / console binary}``. An engine
            without an entry cannot render.
        python: Interpreter for the executor runners (needs Pillow; numpy as well
            for the ``extended`` preset).
        timeout_sec: Limit for one tree, engine start included.
        low_priority: Start the engine below normal priority (Windows).
    """

    def __init__(
        self,
        runtime_dir: str | Path,
        engine_bins: Optional[Mapping[str, str]] = None,
        python: Optional[str] = None,
        timeout_sec: float = 1800.0,
        low_priority: bool = False,
        catalog: Optional[dict] = None,
    ):
        self.runtime_dir = Path(runtime_dir)
        self.engine_bins = {_check_engine(k): str(v) for k, v in (engine_bins or {}).items()}
        self.python = python or sys.executable
        self.timeout_sec = timeout_sec
        self.low_priority = low_priority
        self.catalog = catalog or load_catalog()

    # ── setup ────────────────────────────────────────────────────────────────

    def executor_dir(self, engine: str) -> Path:
        return self.runtime_dir / self.catalog["engines"][_check_engine(engine)]["folder"]

    def prepare(self, engines=None, download: bool = True) -> dict:
        """Fetch the binary parts for ``engines`` and lay this checkout's code over them.

        ``download=False`` only refreshes the code, for a runtime folder that was
        filled by hand or on a machine without network access.
        """
        engines = [_check_engine(e) for e in (engines or self.engine_bins or ENGINES)]
        marker_path = self.runtime_dir / MARKER
        marker = {}
        if marker_path.is_file():
            marker = json.loads(marker_path.read_text(encoding="utf-8"))
        revision = self.catalog["revision"]
        have = set(marker.get("engines", [])) if marker.get("revision") == revision else set()

        missing = [e for e in engines if e not in have]
        if download and missing:
            from huggingface_hub import snapshot_download

            patterns = sorted({p for e in missing for p in self.catalog["engines"][e]["download"]})
            self.runtime_dir.mkdir(parents=True, exist_ok=True)
            snapshot_download(
                repo_id=self.catalog["repo_id"],
                repo_type="dataset",
                revision=revision,
                allow_patterns=patterns,
                local_dir=str(self.runtime_dir),
            )
            have |= set(missing)
            marker_path.write_text(
                json.dumps({"repo_id": self.catalog["repo_id"], "revision": revision,
                            "engines": sorted(have)}, indent=1),
                encoding="utf-8",
            )

        copied = 0
        for engine in ENGINES:                       # an engine may read a sibling's code
            target = self.executor_dir(engine)
            source = code_dir(engine)
            if not target.is_dir() or not source.is_dir():
                continue
            for src in source.rglob("*"):
                if src.is_file() and "__pycache__" not in src.parts and src.name != "README.md":
                    dst = target / src.relative_to(source)
                    if not dst.is_file() or dst.read_bytes() != src.read_bytes():
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(src, dst)
                        copied += 1
        for engine in engines:
            if not (self.executor_dir(engine) / "run_trees.py").is_file():
                raise FileNotFoundError(
                    f"{self.executor_dir(engine)} has no executor; run prepare() with download=True"
                )
        return {"runtime_dir": str(self.runtime_dir), "revision": revision,
                "engines": engines, "code_files_updated": copied}

    # ── render ───────────────────────────────────────────────────────────────

    def render(self, tree_path: str | Path, work_dir: str | Path, engine: str = "ue5",
               preset: Optional[str] = None) -> dict:
        """Compile and render one tree. Returns the video path (or None) and the reports."""
        spec = self.catalog["engines"][_check_engine(engine)]
        if engine not in self.engine_bins:
            raise RuntimeError(f"no binary configured for engine {engine!r}")
        preset = preset or spec["default_preset"]
        if preset is not None and preset not in spec["presets"]:
            raise ValueError(
                f"engine {engine!r} has no preset {preset!r}; available: {spec['presets'] or 'none'}"
            )
        tree_path, work_dir = Path(tree_path).resolve(), Path(work_dir).resolve()
        runner = self.executor_dir(engine) / "run_trees.py"
        if not runner.is_file():
            raise FileNotFoundError(f"{runner} is missing; call prepare() first")
        effect_id = json.loads(tree_path.read_text(encoding="utf-8"))["effect_id"]
        if tree_path.stem != effect_id:
            raise ValueError(f"the tree file must be named after its effect_id ({effect_id}.json)")
        work_dir.mkdir(parents=True, exist_ok=True)

        command = [self.python, str(runner), spec["binary_flag"], self.engine_bins[engine],
                   "--trees", str(tree_path), "--out", str(work_dir)]
        if preset is not None:
            command += ["--preset", preset]
        log_path = work_dir / "runner.log"
        flags = 0
        if self.low_priority and sys.platform == "win32":
            flags = subprocess.BELOW_NORMAL_PRIORITY_CLASS
        with open(log_path, "w", encoding="utf-8", errors="replace") as log:
            proc = subprocess.run(command, cwd=str(runner.parent), stdout=log,
                                  stderr=subprocess.STDOUT, timeout=self.timeout_sec,
                                  creationflags=flags)

        if engine == "ue5":
            video = work_dir / "videos" / f"{effect_id}.mp4"
            report = _read_json(work_dir / "reports" / f"{effect_id}.report.json")
            summary = _read_json(work_dir / "summary.json")
            degraded = list(report.get("degraded") or [])
            code_errors = list((summary.get("prepare_errors") or {}).get(effect_id, []))
            notes = []
        else:
            video = work_dir / f"{effect_id}.mp4"
            summary = {}
            report = _read_json(work_dir / "report.json").get(effect_id, {})
            degraded = list(report.get("degraded") or [])
            code_errors = []
            # Fields the base executor does not apply (Godot) and how the screen layer was
            # approximated (Unity). They are not counted as degraded by the executors.
            notes = list(report.get("same_as_ue") or []) + list(report.get("unity_warnings") or [])
        return {
            "engine": engine,
            "preset": preset,
            "video_path": str(video) if video.is_file() and video.stat().st_size > 0 else None,
            "degraded": degraded,
            "code_errors": code_errors,
            "notes": notes,
            "engine_report": report,
            "summary": summary,
            "returncode": proc.returncode,
            "log_path": str(log_path),
        }


def _read_json(path: Path) -> dict:
    if not path.is_file():
        return {}
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    return data if isinstance(data, dict) else {}
