"""Portable JSON recursion-depth probes across supported CPython versions (3.11-3.14+)."""

from __future__ import annotations

import json


def _probe_loads_depth() -> int:
    depth = 2_000
    while depth <= 1_000_000:
        try:
            json.loads("[" * depth + "]" * depth)
        except RecursionError:
            return depth
        depth *= 2
    raise RuntimeError("json.loads did not hit RecursionError within 1_000_000 levels")


def _probe_dumps_depth() -> int:
    depth = 2_000
    while depth <= 1_000_000:
        nested: list[object] = []
        for _ in range(depth):
            nested = [nested]
        try:
            json.dumps(nested)
        except RecursionError:
            return depth
        depth *= 2
    raise RuntimeError("json.dumps did not hit RecursionError within 1_000_000 levels")


# Exceeds CPython's C-stack JSON limit on every supported Python version and OS stack size.
DEEP_LOADS_DEPTH: int = _probe_loads_depth()
DEEP_DUMPS_DEPTH: int = _probe_dumps_depth()
DEEP_JSON_DEPTH: int = max(DEEP_LOADS_DEPTH, DEEP_DUMPS_DEPTH)
