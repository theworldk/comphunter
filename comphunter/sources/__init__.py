"""comphunter 数据源注册：统一接口 search(keyword,limit) / part(identifier)。

每个模块必须定义 NAME，以及可选的 search()/part()；未配置的源在调用时抛
NotConfigured，统一由上层捕获并如实上报。
"""

from __future__ import annotations

import importlib

_FREE = ["lceda", "lcsc", "jlc"]          # 免 key，开箱即用
_KEYED = ["mouser", "digikey"]           # 需 API key，有才启用

SOURCES = {}
for _m in _FREE + _KEYED:
    try:
        mod = importlib.import_module(f".{_m}", __package__)
        SOURCES[getattr(mod, "NAME", _m)] = mod
    except Exception as _e:               # pragma: no cover - fail open
        pass

DEFAULT_ORDER = ["lceda", "lcsc", "jlc", "mouser", "digikey"]


def available() -> list:
    return [name for name in DEFAULT_ORDER if name in SOURCES]


def describe(name: str) -> str:
    mod = SOURCES[name]
    doc = (mod.__doc__ or "").strip().splitlines()
    return doc[0] if doc else name
