"""comphunter 本地存储：查询历史日志 + 元器件收藏（纯标准库，零依赖）。

数据目录：默认 ``~/.comphunter``，可用环境变量 ``COMPHUNTER_DATA_DIR`` 覆盖。

  favorites.json  —— 收藏的元器件（按规范化 id 去重，含价格快照与购买链接）
  history.jsonl   —— 查询历史日志（追加式，一行一条 JSON，便于下次快速复用）

所有读写都是尽力而为：数据目录不可写/文件损坏时静默降级，绝不影响检索主流程。
"""

from __future__ import annotations

import json
import os
import threading
import time

_LOCK = threading.Lock()

DEFAULT_DIRNAME = ".comphunter"


def data_dir() -> str:
    """返回数据目录（自动创建）。"""
    d = os.environ.get("COMPHUNTER_DATA_DIR") or os.path.join(
        os.path.expanduser("~"), DEFAULT_DIRNAME)
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        pass
    return d


def _path(name: str) -> str:
    return os.path.join(data_dir(), name)


def _now_iso() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def norm_id(ident) -> str:
    """规范化收藏 id：去空白、转大写，最多 64 字符。"""
    return str(ident or "").strip().upper()[:64]


# ---------------------------------------------------------------------------
# 收藏（favorites.json）
# ---------------------------------------------------------------------------

def load_favorites() -> dict:
    """{norm_id: entry}；文件缺失/损坏时返回空 dict。"""
    try:
        with open(_path("favorites.json"), "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    if isinstance(data, dict):
        out = {}
        for k, v in data.items():
            if isinstance(v, dict) and v.get("id"):
                out[norm_id(k)] = v
        return out
    if isinstance(data, list):                      # 兼容旧格式
        return {norm_id(e["id"]): e for e in data
                if isinstance(e, dict) and e.get("id")}
    return {}


def _save_favorites(favs: dict) -> None:
    p = _path("favorites.json")
    tmp = p + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(favs, f, ensure_ascii=False, indent=1)
        os.replace(tmp, p)
    except OSError:
        pass


def _snapshot_from(snapshot) -> dict:
    """从 resolve_part 的输出里提取第一条含购买链接的价格快照字段。"""
    base = {"mpn": "", "brand": "", "package": "", "currency": "",
            "price1": None, "stock": None, "url": "", "breaks": []}
    for r in (snapshot or {}).get("records") or []:
        if not (r.get("url") and r.get("currency")):
            continue
        base["mpn"] = r.get("mpn") or base["mpn"]
        base["brand"] = r.get("brand") or base["brand"]
        base["package"] = r.get("package") or base["package"]
        base["currency"] = r.get("currency")
        base["url"] = r.get("url")
        base["stock"] = r.get("stock")
        breaks = [b for b in (r.get("price_breaks") or []) if isinstance(b, dict)]
        if breaks:
            base["breaks"] = breaks[:3]
            base["price1"] = breaks[0].get("price")
        break
    return base


def add_favorite(ident, note: str = "", snapshot=None) -> dict:
    """收藏一个料号；已存在则刷新快照。

    snapshot 可选：resolve_part 的输出（用于存下当前价格/购买链接）。
    返回 {"created": bool, "entry": {...}}。
    """
    key = norm_id(ident)
    if not key:
        raise ValueError("无效的料号")
    with _LOCK:
        favs = load_favorites()
        prev = favs.get(key)
        snap = _snapshot_from(snapshot) if snapshot else {}
        entry = {
            "id": key,
            "raw": str(ident).strip(),
            "note": (note or "").strip() or (prev or {}).get("note") or "",
            "added": (prev or {}).get("added") or _now_iso(),
            "updated": _now_iso(),
            "mpn": snap.get("mpn") or (prev or {}).get("mpn") or "",
            "brand": snap.get("brand") or (prev or {}).get("brand") or "",
            "package": snap.get("package") or (prev or {}).get("package") or "",
            "currency": snap.get("currency") or (prev or {}).get("currency") or "",
            "price1": snap.get("price1") if snap.get("price1") is not None \
                else (prev or {}).get("price1"),
            "stock": snap.get("stock") if snap.get("stock") is not None \
                else (prev or {}).get("stock"),
            "url": snap.get("url") or (prev or {}).get("url") or "",
            "breaks": snap.get("breaks") or (prev or {}).get("breaks") or [],
        }
        created = key not in favs
        favs[key] = entry
        _save_favorites(favs)
        return {"created": created, "entry": entry}


def remove_favorite(ident) -> bool:
    """删除收藏；不存在返回 False。"""
    key = norm_id(ident)
    if not key:
        return False
    with _LOCK:
        favs = load_favorites()
        if key not in favs:
            return False
        del favs[key]
        _save_favorites(favs)
        return True


def get_favorite(ident):
    return load_favorites().get(norm_id(ident))


def list_favorites() -> list:
    """按收藏时间倒序（最新在前）。"""
    favs = list(load_favorites().values())
    favs.sort(key=lambda e: e.get("added") or "", reverse=True)
    return favs


# ---------------------------------------------------------------------------
# 查询历史（history.jsonl）
# ---------------------------------------------------------------------------

def record_history(kind: str, query: str = "", extra=None) -> None:
    """追加一条查询历史。任何异常都静默忽略，绝不影响主流程。"""
    entry = {
        "ts": _now_iso(),
        "ts_unix": int(time.time()),
        "kind": str(kind or "")[:24],
        "query": str(query or "")[:300],
        "extra": extra or {},
    }
    try:
        with _LOCK:
            with open(_path("history.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass


def list_history(limit: int = 20, kinds=None) -> list:
    """取最近 limit 条历史（按时间倒序）；kinds 可按类型过滤。"""
    try:
        with open(_path("history.jsonl"), "r", encoding="utf-8") as f:
            lines = f.readlines()
    except OSError:
        return []
    kinds = set(kinds or [])
    out = []
    for ln in reversed(lines):
        line = ln.strip()
        if not line:
            continue
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if kinds and e.get("kind") not in kinds:
            continue
        out.append(e)
        if len(out) >= max(1, int(limit)):
            break
    return out


def history_count_by_kind() -> dict:
    try:
        with open(_path("history.jsonl"), "r", encoding="utf-8") as f:
            lines = f.readlines()
    except OSError:
        return {}
    from collections import Counter
    cnt = Counter()
    for ln in lines:
        try:
            cnt[json.loads(ln).get("kind", "?")] += 1
        except ValueError:
            continue
    return dict(cnt)


def clear_history() -> int:
    """清空历史日志（旧文件备份为 history.jsonl.bak），返回删除条数。"""
    p = _path("history.jsonl")
    n = 0
    with _LOCK:
        try:
            with open(p, "r", encoding="utf-8") as f:
                n = sum(1 for _ in f)
        except OSError:
            n = 0
        try:
            if os.path.exists(p):
                os.replace(p, p + ".bak")
        except OSError:
            pass
    return n
