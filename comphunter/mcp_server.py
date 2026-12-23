"""comphunter MCP Server（零依赖：JSON-RPC 2.0 over stdio，Content-Length 帧）。

让任何支持 MCP 的 AI 客户端（如 Cursor、Claude Desktop 等）直接调用元器件检索与比价能力。

  python -m comphunter.mcp_server          # 以 stdio 模式启动
  python -m comphunter mcp                 # 等价入口

协议专注核心方法：initialize / ping / tools/list / tools/call。
⚠️ 协议流量只走 stdout（Content-Length 帧）；日志一律走 stderr，避免污染。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import traceback
from concurrent.futures import ThreadPoolExecutor

from . import __version__
from . import store
from .compare import DEFAULT_USD_CNY, compare
from .search import by_params, search as search_all
from .sources import SOURCES
from .bom import build_plan, parse_bom, quote_bom
from .cli import DEFAULTS, substitute_all, resolve_variants
from .sources.common import NotConfigured, SourceError, at_qty, is_lcsc_code

PROTOCOL_VERSION = "2024-11-05"


def log(*a):
    print("[comphunter-mcp]", *a, file=sys.stderr, flush=True)


def send(obj: dict) -> None:
    """Frame a JSON-RPC message with Content-Length (MCP stdio transport)."""
    data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    frame = (f"Content-Length: {len(data)}\r\n\r\n").encode("ascii") + data
    sys.stdout.buffer.write(frame)
    sys.stdout.buffer.flush()


def _utf8_stdio() -> None:
    """Force UTF-8 output so Chinese renders correctly on any terminal."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass


def _run(fn, *a):
    try:
        return fn(*a), None
    except (NotConfigured, SourceError, ValueError, KeyError) as e:
        return None, f"{type(e).__name__}: {e}"
    except Exception as e:                    # pragma: no cover - belt & braces
        return None, f"{type(e).__name__}: {e}"


def _record(kind, query, extra=None):
    """记录查询历史日志（尽力而为，MCP 协议流量只走 stdout，此处不影响）。"""
    try:
        store.record_history(kind, query, extra or {})
    except Exception:
        pass


# ---------------- tool implementations ----------------
def _resolve_part(ident: str):
    """C 号或 MPN -> 聚集所有可用源的 canonical record 列表。

    先解析 LCSC C 编号；否则当 MPN 用立创中国搜索定位到 C 号，
    再并行拉取 立创中国(CNY)/立创国际(USD)/嘉立创(USD) 三源详情，
    配置了 Mouser/DigiKey key 时追加海外源。
    """
    ident = ident.strip()
    records, errors = [], {}
    codes, mpn = [], None
    if is_lcsc_code(ident):
        codes = [ident.upper()]
    else:
        mpn = ident
        try:
            _, items = SOURCES["lceda"].search(mpn, 20)
            exact = [r for r in items if (r["mpn"] or "").upper() == mpn.upper()]
            codes = [r["sku"] for r in exact]
        except Exception as e:
            errors["lceda"] = str(e)
    jobs = [(s, c) for s in ("lceda", "lcsc", "jlc") for c in codes]
    if jobs:
        with ThreadPoolExecutor(max_workers=len(jobs)) as ex:
            futs = {ex.submit(_run, SOURCES[s].part, c): (s, c) for s, c in jobs}
            for f, (s, c) in futs.items():
                rec, e = f.result()
                if e:
                    errors[f"{s}:{c}"] = e
                elif rec:
                    records.append(rec)
    if not mpn:
        mpn = next((r["mpn"] for r in records if r.get("mpn")), None)
    if mpn and "mouser" in SOURCES and os.environ.get("MOUSER_SEARCH_API_KEY"):
        try:
            r = SOURCES["mouser"].part(mpn)
            if r:
                records.append(r)
        except Exception as e:
            errors["mouser"] = str(e)
    if mpn and "digikey" in SOURCES and os.environ.get("DIGIKEY_CLIENT_ID"):
        try:
            r = SOURCES["digikey"].part(mpn)
            if r:
                records.append(r)
        except Exception as e:
            errors["digikey"] = str(e)
    return records, errors


def _tool_search(params: dict) -> dict:
    keyword = str(params.get("keyword", "")).strip()
    if not keyword:
        return {"error": "keyword 必填"}
    limit = min(int(params.get("limit", 10)), 50)
    source = params.get("source", "lceda")
    _record("search", keyword, {"source": source, "limit": limit})
    out = search_all(keyword, sources=[source], limit=limit)
    return {"query": keyword, "source": source, "total": len(out["records"]),
            "records": out["records"], "errors": out["errors"]}


def _tool_part(params: dict) -> dict:
    ident = str(params.get("id", params.get("ident", ""))).strip()
    if not ident:
        return {"error": "id 必填（C 号或型号）"}
    qtys = [int(q) for q in re.split(r"[,\s]+", str(params.get("qty", "")).strip()) if q]
    _record("part", ident, {"qty": params.get("qty", "")})
    records, errors = _resolve_part(ident)
    if qtys:
        for r in records:
            r["at_qty"] = [at_qty(r, q) for q in qtys]
    return {"query": ident, "records": records, "errors": errors,
            "qtys": qtys or None}


def _tool_compare(params: dict) -> dict:
    ident = str(params.get("id", params.get("ident", ""))).strip()
    if not ident:
        return {"error": "id 必填"}
    qtys = [int(q) for q in re.split(r"[,\s]+", str(params.get("qty", "1,10,100,1000")).strip()) if q]
    _record("compare", ident, {"qty": ",".join(str(q) for q in qtys),
                               "force_cny": bool(params.get("force_cny", False))})
    force_cny = bool(params.get("force_cny", False))
    rate = params.get("rate")
    try:
        rate = float(rate) if rate is not None else DEFAULT_USD_CNY
    except (TypeError, ValueError):
        rate = DEFAULT_USD_CNY
    records, errors = _resolve_part(ident)
    if not records:
        return {"query": ident, "error": "无价格记录", "errors": errors}
    result = compare(records, qtys, usd_cny=rate, force_cny=force_cny)
    result["query"] = ident
    result["errors"].extend(f"{k}: {v}" for k, v in errors.items())
    return result


def _tool_params(params: dict) -> dict:
    keyword = str(params.get("keyword", "")).strip()
    require = params.get("require", [])
    if isinstance(require, str):
        require = re.split(r"\s*;\s*", require)
    conds = {}
    for kv in require:
        m = re.match(r"^\s*([^=><]+?)\s*(>=|<=|=|>|<)\s*(.+?)\s*$", str(kv))
        if not m:
            return {"error": f"无效参数条件: {kv}"}
        k, op, v = m.group(1), m.group(2), m.group(3)
        conds[k] = (v if op == "=" else op + v)
    if not keyword:
        return {"error": "keyword 必填"}
    limit = min(int(params.get("limit", 8)), 30)
    _record("params", keyword, {"require": require, "limit": limit})
    return by_params(keyword, conds, limit=limit)


def _tool_datasheet(params: dict) -> dict:
    ident = str(params.get("id", params.get("ident", "") or params.get("url", ""))).strip()
    if not ident:
        return {"error": "id 必填（C号/型号/URL）"}
    out_dir = params.get("out", "datasheets")
    _record("datasheet", ident)
    from .sources.common import http
    if re.match(r"https?://", ident):
        urls = [ident]
    else:
        records, _ = _resolve_part(ident)
        urls = [r["datasheet"] for r in records if r.get("datasheet")]
    if not urls:
        return {"query": ident, "error": "无数据手册 URL"}
    os.makedirs(out_dir, exist_ok=True)
    seen = set()
    for u in urls:
        if u in seen:
            continue
        seen.add(u)
        try:
            status, _, body = http(u, headers={"Accept": "application/pdf,*/*"}, timeout=60)
            if status != 200 or not body.startswith(b"%PDF"):
                continue
            stem = re.sub(r"[^\w.\-]+", "_", re.sub(r"[?].*$", "", u.split("/")[-1])) or "datasheet"
            if stem.lower().endswith(".pdf"):
                stem = stem[:-4]
            path = os.path.join(out_dir, f"{stem}.pdf")
            with open(path, "wb") as f:
                f.write(body)
            return {"query": ident, "url": u, "path": path, "bytes": len(body)}
        except SourceError:
            continue
    return {"query": ident, "error": "下载失败", "tried": len(seen)}


def _tool_check(params: dict) -> dict:
    rows = []
    for s, op, arg in [("lceda", "part", "C8734"), ("lcsc", "part", "C8734"),
                       ("jlc", "part", "C8734")]:
        res, e = _run(getattr(SOURCES[s], op), arg)
        rows.append({"source": s, "ok": bool(res) and not e, "detail": (str(e) if e else "ok")})
    return {"rows": rows, "all_ok": all(r["ok"] for r in rows)}


# ---------------- favorites / history ----------------
def _tool_favorite_add(params: dict) -> dict:
    ident = str(params.get("id", params.get("ident", ""))).strip()
    if not ident:
        return {"error": "id 必填（C 号或型号）"}
    note = str(params.get("note") or "")
    records, errors = [], {}
    try:
        records, errors = _resolve_part(ident)          # 尽力抓当前价格/链接
    except Exception as e:
        errors = {"resolve": str(e)}
    res = store.add_favorite(ident, note=note, snapshot={"records": records})
    return {"created": res["created"], "favorite": res["entry"], "errors": errors}


def _tool_favorite_list(params: dict) -> dict:
    return {"favorites": store.list_favorites()}


def _tool_favorite_remove(params: dict) -> dict:
    ident = str(params.get("id", "")).strip()
    if not ident:
        return {"error": "id 必填"}
    return {"id": ident, "removed": store.remove_favorite(ident)}


def _tool_favorite_prices(params: dict) -> dict:
    ids = params.get("ids")
    if isinstance(ids, str):
        ids = [x.strip() for x in re.split(r"[,\s]+", ids) if x.strip()]
    wanted = {x.strip().upper() for x in (ids or [])} if ids else None
    qtys = [int(q) for q in re.split(r"[,\s]+", str(params.get("qty", "")).strip()) if q] or [1]
    favs = [f for f in store.list_favorites()
            if not wanted or f["id"] in wanted]
    if not favs:
        return {"error": "无收藏", "qtys": qtys, "rows": []}
    rows = []
    with ThreadPoolExecutor(max_workers=4) as ex:
        futs = {ex.submit(_resolve_part, f["id"]): f for f in favs}
        for f, fav in futs.items():
            try:
                records, errors = f.result()
            except Exception as e:
                records, errors = [], {"resolve": str(e)}
            store.add_favorite(fav["id"], snapshot={"records": records})
            if qtys:
                for r in records:
                    r["at_qty"] = [at_qty(r, q) for q in qtys]
            rows.append({"favorite": store.get_favorite(fav["id"]),
                         "records": records, "errors": errors})
    return {"qtys": qtys, "rows": rows}


def _tool_history(params: dict) -> dict:
    limit = min(int(params.get("limit", 20) or 20), 200)
    kinds = params.get("kinds")
    if isinstance(kinds, str):
        kinds = [k.strip() for k in re.split(r"[,\s]+", kinds) if k.strip()]
    return {"entries": store.list_history(limit, kinds),
            "counts": store.history_count_by_kind()}


def _tool_substitute(params: dict) -> dict:
    ident = str(params.get("id", params.get("ident", ""))).strip()
    if not ident:
        return {"error": "id 必填（C 号或型号）"}
    qtys = [int(q) for q in re.split(r"[,\s]+", str(params.get("qty", "1,10,100,1000")).strip()) if q]
    sources = [s.strip() for s in str(params.get("sources", "")).split(",") if s.strip()] or None
    force_cny = bool(params.get("force_cny", False))
    rate = params.get("rate")
    try:
        rate = float(rate) if rate is not None else DEFAULT_USD_CNY
    except (TypeError, ValueError):
        rate = DEFAULT_USD_CNY
    _record("substitute", ident, {"qty": ",".join(str(q) for q in qtys),
                                    "force_cny": force_cny})
    return substitute_all(ident, sources, qtys, rate, force_cny)

def _tool_resolve(params: dict) -> dict:
    mpn = str(params.get("mpn", params.get("id", ""))).strip()
    if not mpn:
        return {"error": "mpn 必填（厂商型号）"}
    limit = min(int(params.get("limit", 8)), 30)
    qtys = [int(q) for q in re.split(r"[,\s]+", str(params.get("qty", "")).strip()) if q]
    sources = [s.strip() for s in str(params.get("sources", "")).split(",") if s.strip()] or None
    _record("resolve", mpn, {"limit": limit})
    return resolve_variants(mpn, sources, qtys, limit)

def _tool_bom(params: dict) -> dict:
    """整张 BOM 清单批量报价：逐行多源比价 + 供应商汇总，C 号自动补全精确型号。"""
    text = str(params.get("text") or "").strip()
    if not text:
        return {"error": "text 必填：粘贴 BOM 文本（CSV/TSV，每行 料号,数量,位号，如 STM32F103C8T6,100,U1）"}
    rows = parse_bom(text)
    if not rows:
        return {"error": "未解析到任何料号，支持 CSV/TSV，列名如 mpn,型号 / qty,数量 / refs,位号"}
    _record("bom", rows[0].get("ident") or "", {"lines": len(rows),
                                                 "plan": bool(params.get("plan"))})
    result = quote_bom(rows)
    if params.get("plan"):
        result["plan"] = build_plan(result, prefer=str(params.get("plan_currency") or "CNY"))
    return {"lines": len(result["rows"]), "rows": result["rows"],
            "summary": result["summary"], "errors": result["errors"],
            "plan": result.get("plan")}


# ---------------- MCP plumbing ----------------
TOOLS = [
    {"name": "search_components",
     "description": "按关键词/型号检索元器件（默认立创中国，覆盖最全）。返回候选列表，每条含 C 编号、型号、品牌、封装、库存、阶梯价、datasheet 与可直达的购买 URL。",
     "inputSchema": {"type": "object", "properties": {
         "keyword": {"type": "string", "description": "关键词/型号，如 stm32f103c8t6 或 LDO 3.3V SOT-23"},
         "source": {"type": "string", "enum": ["lceda", "lcsc", "jlc", "mouser", "digikey"], "default": "lceda"},
         "limit": {"type": "integer", "default": 10}},
         "required": ["keyword"]}},
    {"name": "get_component",
     "description": "按 C 编号或型号跨源查询价格/库存/参数/替代料（立创中国 CNY + 立创国际 USD + 嘉立创 USD，若配置 key 则含 Mouser/DigiKey）。带 qty 可给出指定采购量的单价。",
     "inputSchema": {"type": "object", "properties": {
         "id": {"type": "string", "description": "C 编号（如 C8734）或厂商型号（如 STM32F103C8T6）"},
         "qty": {"type": "string", "description": "采购数量，逗号分隔，如 1,100,1000"}},
         "required": ["id"]}},
    {"name": "compare_prices",
     "description": "价格比对：把各数据源阶梯价按同一采购数量对齐，分币种给出最低价供应商与直达购买链接。force_cny=true 时按汇率把 USD 折算成 CNY（标注估算）。",
     "inputSchema": {"type": "object", "properties": {
         "id": {"type": "string", "description": "C 编号或型号"},
         "qty": {"type": "string", "default": "1,10,100,1000"},
         "force_cny": {"type": "boolean", "default": False},
         "rate": {"type": "number", "description": "USD->CNY 汇率（默认 7.2，估算用）"}},
         "required": ["id"]}},
    {"name": "search_by_params",
     "description": "按结构化参数筛选元器件（如用户要 Cortex-M3、IO≥30、LQFP-48 的 MCU）。先用关键词找候选，再用立创国际站参数表过滤，命中项含价格与购买链接；未命中列出参数不符的候选。",
     "inputSchema": {"type": "object", "properties": {
         "keyword": {"type": "string", "description": "基础型号/关键词，如 stm32f103"},
         "require": {"type": "array", "items": {"type": "string"},
                     "description": "参数条件数组，如 ['CPU Core=Cortex-M3', 'Number of I/O>=30', '封装=LQFP-48']"},
         "limit": {"type": "integer", "default": 8}},
         "required": ["keyword"]}},
    {"name": "get_datasheet",
     "description": "获取/下载数据手册 PDF。传 C 号/型号自动解析数据手册 URL 并下载；传 URL 直接下载。返回本地文件路径。",
     "inputSchema": {"type": "object", "properties": {
         "id": {"type": "string", "description": "C 编号、型号或 PDF URL"},
         "out": {"type": "string", "default": "datasheets"}},
         "required": ["id"]}},
    {"name": "check_sources",
     "description": "各数据源健康检查，返回每个源是否可用。",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "favorite_add",
     "description": "收藏一个元器件（C 号或型号），自动抓取当前价格/库存/购买链接快照并可加备注，下次购买可直接 favorite_prices / favorite_list 快速查价。",
     "inputSchema": {"type": "object", "properties": {
         "id": {"type": "string", "description": "C 编号或型号，如 C8734 或 STM32F103C8T6"},
         "note": {"type": "string", "description": "备注，如 主力MCU"}},
         "required": ["id"]}},
    {"name": "favorite_list",
     "description": "列出全部收藏（含价格快照与直达购买链接），按收藏时间倒序。",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "favorite_remove",
     "description": "取消收藏一个元器件。",
     "inputSchema": {"type": "object", "properties": {
         "id": {"type": "string", "description": "要取消收藏的 C 号或型号"}},
         "required": ["id"]}},
    {"name": "favorite_prices",
     "description": "刷新全部收藏（或指定 ids）的实时价格/库存与购买链接，同时更新收藏快照；带 qty 可给出对应采购量单价。",
     "inputSchema": {"type": "object", "properties": {
         "ids": {"type": "array", "items": {"type": "string"}, "description": "可选：只刷新这些收藏"},
         "qty": {"type": "string", "default": "1", "description": "采购数量档位，如 1,100,1000"}}}},
    {"name": "history",
     "description": "查看查询历史日志（search/part/compare/params/datasheet/bom 自动记录），可按类型过滤，方便复用之前的检索条件；也返回按类型统计。",
     "inputSchema": {"type": "object", "properties": {
         "limit": {"type": "integer", "default": 20},
         "kinds": {"type": "array", "items": {"type": "string"}, "description": "如 ['search','part']"}}}},
    {"name": "find_substitutes",
     "description": "替代料 + 比价：输入主料 C 号/型号，返回官方替代料清单（含型号/品牌/封装）并跨源比价，标出每个采购数量的最低价与直达购买链接。常用场景：主料缺货或太贵时找可替换件。",
     "inputSchema": {"type": "object", "properties": {
         "id": {"type": "string", "description": "主料 C 编号或型号，如 C8734 或 STM32F103C8T6"},
         "qty": {"type": "string", "default": "1,10,100,1000"},
         "sources": {"type": "string", "description": "数据源，逗号分隔，默认 lceda,lcsc,jlc"},
         "force_cny": {"type": "boolean", "default": False},
         "rate": {"type": "number", "description": "USD->CNY 汇率（默认 7.2）"}},
         "required": ["id"]}},
    {"name": "resolve_variants",
     "description": "型号解析：把厂商型号展开为全部 C 号变体（同一 MPN 的不同包装/封装，以及同系列国产兼容料），每个变体附封装/库存/跨源最低价与购买链接。",
     "inputSchema": {"type": "object", "properties": {
         "mpn": {"type": "string", "description": "厂商型号，如 STM32F103C8T6"},
         "qty": {"type": "string", "description": "采购数量档位，逗号分隔（可选）"},
         "sources": {"type": "string", "description": "数据源，逗号分隔，默认 lceda,lcsc,jlc"},
         "limit": {"type": "integer", "default": 8}},
         "required": ["mpn"]}},
    {"name": "quote_bom",
     "description": "BOM 批量报价：粘贴整张元器件清单（CSV/TSV，每行 料号,数量,位号；可直接贴 Excel 复制的表格），逐行多源比价并汇总各供应商总额。plan=true 时额外返回最优采购计划：每行在首选币种内取总价最低供应商（该币种无报价回退其他币种）。C 号或完整型号会自动补全精确型号；含糊型号会列出候选供选择。",
     "inputSchema": {"type": "object", "properties": {
         "text": {"type": "string", "description": "BOM 文本，如 STM32F103C8T6,100,U1\nC8734,50,U2\nAMS1117-3.3,20,U3"},
         "plan": {"type": "boolean", "default": False, "description": "是否生成最优采购计划（每行选最低价供应商）"},
         "plan_currency": {"type": "string", "default": "CNY", "description": "采购计划首选币种，如 CNY/USD"}},
         "required": ["text"]}},
]


def _handle(method: str, params: dict) -> dict:
    if method == "tools/list":
        return {"tools": TOOLS}
    if method == "tools/call":
        name = params.get("name", "")
        args = params.get("arguments") or {}
        fn = {"search_components": _tool_search, "get_component": _tool_part,
              "compare_prices": _tool_compare, "search_by_params": _tool_params,
              "get_datasheet": _tool_datasheet, "check_sources": _tool_check,
              "favorite_add": _tool_favorite_add, "favorite_list": _tool_favorite_list,
              "favorite_remove": _tool_favorite_remove, "favorite_prices": _tool_favorite_prices,
              "history": _tool_history, "quote_bom": _tool_bom,
              "find_substitutes": _tool_substitute, "resolve_variants": _tool_resolve}.get(name)
        if not fn:
            return {"content": [{"type": "text", "text": f"未知工具: {name}"}], "isError": True}
        try:
            text = json.dumps(fn(args), ensure_ascii=False, indent=1)
        except Exception as e:
            text = json.dumps({"error": f"{type(e).__name__}: {e}",
                               "trace": traceback.format_exc(limit=3)}, ensure_ascii=False, indent=1)
        return {"content": [{"type": "text", "text": text}], "isError": False}
    return {"content": [{"type": "text", "text": f"unknown method {method}"}], "isError": True}


def serve() -> int:
    """Read Content-Length framed JSON-RPC from stdin, respond on stdout."""
    return _frame_loop(sys.stdin.buffer)


def _frame_loop(stdin) -> int:
    while True:
        msg = _read_frame(stdin)
        if msg is None:
            return 0
        rid = msg.get("id")
        method = msg.get("method")
        params = msg.get("params") or {}
        if method == "initialize":
            send({"jsonrpc": "2.0", "id": rid,
                  "result": {"protocolVersion": PROTOCOL_VERSION,
                             "capabilities": {"tools": {}},
                             "serverInfo": {"name": "comphunter", "version": __version__}}})
            continue
        if method == "notifications/initialized":
            continue
        if method == "ping":
            send({"jsonrpc": "2.0", "id": rid, "result": {}})
            continue
        if method == "tools/list":
            send({"jsonrpc": "2.0", "id": rid, "result": _handle("tools/list", {})})
            continue
        if method == "tools/call":
            send({"jsonrpc": "2.0", "id": rid, "result": _handle("tools/call", params)})
            continue
        # unknown method -> JSON-RPC error
        send({"jsonrpc": "2.0", "id": rid,
              "error": {"code": -32601, "message": f"method not found: {method}"}})


def _read_frame(stdin):
    """Read one Content-Length framed message; returns dict or None on EOF."""
    length = None
    while True:
        line = stdin.readline()
        if not line:
            return None
        line = line.decode("utf-8", "replace").strip()
        if not line:
            break
        low = line.lower()
        if low.startswith("content-length:"):
            try:
                length = int(line.split(":", 1)[1].strip())
            except ValueError:
                length = None
    if length is None or length <= 0:
        return None
    body = stdin.read(length)
    if not body:
        return None
    try:
        return json.loads(body)
    except ValueError:
        log("bad json frame")
        return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="comphunter-mcp")
    ap.add_argument("--check", action="store_true", help="仅健康检查后退出")
    a = ap.parse_args(argv)
    _utf8_stdio()
    if a.check:
        res, _ = _run(_tool_check, {})
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return 0 if res.get("all_ok") else 1
    return serve()


if __name__ == "__main__":
    sys.exit(main())

