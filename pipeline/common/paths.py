"""Compatibility import for the shared repository paths."""

import sys

from common import paths

# Keep both import paths on the same module so output-root overrides are shared.
sys.modules[__name__] = paths
