"""
pipeline/common/

Shared, task-agnostic helpers for every Pipeline entry point.

`paths` re-exports `common.paths`, the shared source for input / output locations.

`artifacts` provides shared Prompt rendering, workspace path validation, JSON
persistence, and file-manifest helpers used by code-generation Pipelines.
"""
from . import paths  # noqa: F401

__all__ = ["paths"]
