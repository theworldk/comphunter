"""comphunter Web UI：零依赖（stdlib http.server）中文单页界面。

功能 Tab：检索 / 料号查询 / 价格比对 / 替代料 / 型号解析 / 参数检索 / BOM 批量报价。
数据接口：/api/search /api/part /api/compare /api/substitute /api/resolve /api/params /api/bom
复用 CLI 共享引擎（resolve_part / by_params / compare / substitute_all / resolve_variants / quote_bom）。

启动：py -m comphunter webui [--port 8765] [--no-browser]
"""

from __future__ import annotations

import argparse
import html
import json
import sys
import threading
import urllib.parse
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import store
from .cli import DEFAULTS, resolve_part, substitute_all, resolve_variants
from .compare import DEFAULT_USD_CNY, compare
from .search import by_params, search as search_all
from .bom import build_plan, parse_bom, parse_xlsx, quote_bom, rows_from_input

PAGE = None


def _esc(v):
    return html.escape(str(v)) if v is not None else ""


def _record(kind, query, extra=None):
    """记录查询历史日志（尽力而为，绝不中断主流程）。"""
    try:
        store.record_history(kind, query, extra or {})
    except Exception:
        pass


# ----------------------------------------------------------------------------
# API handlers（返回可 JSON 序列化的 dict/list）
# ----------------------------------------------------------------------------

def _api_search(q: dict) -> dict:
    kw = (q.get("q") or "").strip()
    src = (q.get("source") or "lceda").strip()
    limit = min(int(q.get("limit") or 10), 50)
    _record("search", kw, {"source": src, "limit": limit})
    return search_all(kw, sources=[src], limit=limit)


def _api_part(q: dict) -> dict:
    ident = (q.get("id") or "").strip()
    qtys = [int(x) for x in re_split_int(q.get("qty"))]
    _record("part", ident, {"qty": ",".join(str(x) for x in qtys)})
    return resolve_part(ident, None, qtys)


def _api_compare(q: dict) -> dict:
    ident = (q.get("id") or "").strip()
    qtys = [int(x) for x in re_split_int(q.get("qtys"))] or [1, 10, 100, 1000]
    force = (q.get("force_cny") or "").lower() in ("1", "true", "yes", "on")
    _record("compare", ident, {"qty": ",".join(str(x) for x in qtys)})
    out = resolve_part(ident, None, [])
    records = out.get("records") or []
    if not records:
        return {"query": ident, "error": "no priced records", "errors": out.get("errors", {})}
    result = compare(records, qtys, usd_cny=DEFAULT_USD_CNY, force_cny=force)
    result["buy"] = {r["source"]: {"sku": r.get("sku"), "url": r.get("url")}
                     for r in records}
    return result


def _api_substitute(q: dict) -> dict:
    ident = (q.get("id") or "").strip()
    if not ident:
        return {"error": "id 必填（C 号或型号）"}
    qtys = [int(x) for x in re_split_int(q.get("qty"))] or [1, 10, 100, 1000]
    force = (q.get("force_cny") or "").lower() in ("1", "true", "yes", "on")
    rate = q.get("rate")
    try:
        rate = float(rate) if rate not in (None, "") else None
    except (TypeError, ValueError):
        rate = None
    _record("substitute", ident, {"qty": ",".join(str(x) for x in qtys),
                                   "force_cny": force})
    return substitute_all(ident, None, qtys, rate, force)


def _api_resolve(q: dict) -> dict:
    mpn = (q.get("mpn") or q.get("id") or "").strip()
    if not mpn:
        return {"error": "mpn 必填（厂商型号）"}
    limit = min(int(q.get("limit") or 8), 30)
    qtys = [int(x) for x in re_split_int(q.get("qty"))]
    _record("resolve", mpn, {"limit": limit})
    return resolve_variants(mpn, None, qtys, limit)


def _api_params(q: dict) -> dict:
    kw = (q.get("q") or "").strip()
    require = (q.get("require") or "").strip()
    limit = min(int(q.get("limit") or 8), 30)
    conds = {}
    import re
    for part in re.split(r"[\n;]+", require):
        part = part.strip()
        if not part:
            continue
        if "=" in part:
            k, _, v = part.partition("=")
            conds[k.strip()] = v.strip()
        else:
            conds[part] = ""
    # 把空值条件当作"存在即通过"：改为普通包含查询由 UI 提示
    _record("params", kw, {"require": require, "limit": limit})
    return by_params(kw, conds, limit=limit)


def _api_bom(q: dict, raw_body: bytes = b"") -> dict:
    empty = {"error": "empty", "summary": {"lines": 0, "by_supplier": [], "by_currency_best": []},
             "rows": [], "errors": {}}
    plan = (q.get("plan") or "").lower() in ("1", "true", "yes", "on")
    plan_cur = (q.get("plan_currency") or "CNY").strip().upper() or "CNY"
    if raw_body and raw_body[:4] == b"PK\x03\x04":     # xlsx 二进制
        try:
            rows = parse_xlsx(raw_body)
        except Exception as e:                          # noqa: BLE001
            empty["error"] = f"xlsx 解析失败: {e}"
            return empty
        if not rows:
            return empty
        _record("bom", rows[0].get("ident") or "", {"lines": len(rows), "fmt": "xlsx"})
        result = quote_bom(rows)
        if plan:
            result["plan"] = build_plan(result, prefer=plan_cur)
        result["_input_rows"] = len(rows)
        result["_fmt"] = "xlsx"
        return result
    text = (q.get("text") or "").strip()
    if not text and raw_body:
        text = raw_body.decode("utf-8", "replace").strip()
    if not text:
        return empty
    rows = parse_bom(text)
    if not rows:
        empty["error"] = "no rows"
        return empty
    _record("bom", rows[0].get("ident") or "", {"lines": len(rows),
                                                 "plan": plan})
    result = quote_bom(rows)
    if plan:
        result["plan"] = build_plan(result, prefer=plan_cur)
    result["_input_rows"] = len(rows)
    return result


def re_split_int(s: str):
    import re
    if not s:
        return []
    return [x for x in re.split(r"[,，;；\s]+", str(s)) if x]


# ---------------- 收藏 / 查询历史 API ----------------

def _api_favorites(q: dict) -> dict:
    return {"favorites": store.list_favorites()}


def _api_favorite_add(q: dict) -> dict:
    ident = (q.get("id") or "").strip()
    if not ident:
        return {"error": "id 必填（C 号或型号）"}
    note = (q.get("note") or "").strip()
    try:
        out = resolve_part(ident, None, [1])     # 尽力抓当前价格/链接做快照
    except Exception as e:
        out = {"query": ident, "records": [], "errors": {"resolve": str(e)}}
    res = store.add_favorite(ident, note=note, snapshot=out)
    return {"created": res["created"], "favorite": res["entry"],
            "errors": (out or {}).get("errors", {})}


def _api_favorite_remove(q: dict) -> dict:
    ident = (q.get("id") or "").strip()
    if not ident:
        return {"error": "id 必填"}
    return {"id": ident, "removed": store.remove_favorite(ident)}


def _api_favorites_prices(q: dict) -> dict:
    qtys = [int(x) for x in re_split_int(q.get("qty"))] or [1]
    favs = store.list_favorites()
    if not favs:
        return {"favorites": [], "qtys": qtys, "rows": []}
    rows = []
    with ThreadPoolExecutor(max_workers=4) as ex:
        futs = {ex.submit(resolve_part, e["id"], None, qtys): e for e in favs}
        for f, e in futs.items():
            try:
                out = f.result()
            except Exception:
                out = None
            store.add_favorite(e["id"], snapshot=out)   # 顺手刷新收藏快照
            rows.append({"favorite": store.get_favorite(e["id"]),
                         "records": (out or {}).get("records", []) if out else [],
                         "errors": (out or {}).get("errors", {}) if out else {}})
    return {"favorites": store.list_favorites(), "qtys": qtys, "rows": rows}


def _api_history(q: dict) -> dict:
    import re
    limit = min(int(q.get("limit") or 20), 200)
    kinds = [k.strip() for k in re.split(r"[,，\s]+", q.get("kinds") or "") if k.strip()] or None
    return {"entries": store.list_history(limit, kinds),
            "counts": store.history_count_by_kind()}


# ----------------------------------------------------------------------------
# HTTP handler
# ----------------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    server_version = "comphunter/1.0"

    def _send_json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False, indent=1).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self, text, status=200):
        body = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        return self.rfile.read(n) if n > 0 else b""

    def do_GET(self):  # noqa: N802
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        q = urllib.parse.parse_qs(parsed.query)
        query = {k: v[0] for k, v in q.items()}
        try:
            if path in ("/", "/index.html"):
                return self._send_html(PAGE)
            if path == "/api/search":
                return self._send_json(_api_search(query))
            if path == "/api/part":
                return self._send_json(_api_part(query))
            if path == "/api/compare":
                return self._send_json(_api_compare(query))
            if path == "/api/substitute":
                return self._send_json(_api_substitute(query))
            if path == "/api/resolve":
                return self._send_json(_api_resolve(query))
            if path == "/api/params":
                return self._send_json(_api_params(query))
            if path == "/api/bom":
                return self._send_json(_api_bom(query))
            if path == "/api/favorites":
                return self._send_json(_api_favorites(query))
            if path == "/api/favorite/add":
                return self._send_json(_api_favorite_add(query))
            if path == "/api/favorite/remove":
                return self._send_json(_api_favorite_remove(query))
            if path == "/api/favorites/prices":
                return self._send_json(_api_favorites_prices(query))
            if path == "/api/history":
                return self._send_json(_api_history(query))
            if path == "/api/history/clear":
                return self._send_json({"cleared": store.clear_history()})
            if path == "/api/health":
                return self._send_json({"ok": True, "service": "comphunter", "sources": DEFAULTS})
            self._send_json({"error": "not found"}, 404)
        except Exception as e:  # noqa: BLE001
            self._send_json({"error": type(e).__name__, "message": str(e)}, 500)

    def do_POST(self):  # noqa: N802
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path == "/api/bom":
            # 先取 URL query（支持 ?plan=1&plan_currency=CNY），再合并请求体
            q = {k: v[0] for k, v in urllib.parse.parse_qs(parsed.query).items()}
            body = self._read_body()
            if body[:4] == b"PK\x03\x04":            # xlsx 二进制直接交给解析器
                return self._send_json(_api_bom(q, raw_body=body))
            # 支持 urlencoded 表单(text=...) 或原始文本
            if body:
                try:
                    dec = body.decode("utf-8")
                    if dec.lstrip().startswith("{"):
                        q.update(json.loads(dec))
                    elif "=" in dec:
                        q.update({k: v[0] for k, v in
                                  urllib.parse.parse_qs(dec).items()})
                    else:
                        q.setdefault("text", dec)
                except Exception:  # noqa: BLE001
                    q.setdefault("text", body.decode("utf-8", "replace"))
            return self._send_json(_api_bom(q))
        self._send_json({"error": "not found"}, 404)

    def log_message(self, fmt, *args):  # 精简访问日志
        sys.stderr.write("[webui] %s\n" % (fmt % args))


# ----------------------------------------------------------------------------
# 页面
# ----------------------------------------------------------------------------

def _build_page() -> str:
    return HTML_TEMPLATE


def cmd_webui(args) -> int:
    global PAGE
    PAGE = _build_page()
    host, port = args.host, args.port
    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.daemon_threads = True
    url = f"http://{host}:{port}/"
    print(f"Comphunter Web UI: {url}")
    print("按 Ctrl+C 停止服务。")
    if not args.no_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")
    finally:
        httpd.server_close()
    return 0


# ----------------------------------------------------------------------------
# 单页中文界面（内联 CSS/JS，无任何外部依赖）
# ----------------------------------------------------------------------------

HTML_TEMPLATE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>元器件检索与比价 Agent</title>
<style>
  :root { --bg:#0f172a; --card:#1e293b; --line:#334155; --fg:#e2e8f0;
          --acc:#38bdf8; --ok:#34d399; --warn:#fbbf24; --err:#f87171; }
  * { box-sizing:border-box; }
  body { margin:0; font-family:"Segoe UI","Microsoft YaHei",system-ui,sans-serif;
         background:var(--bg); color:var(--fg); }
  header { padding:18px 24px; border-bottom:1px solid var(--line);
           background:linear-gradient(90deg,#0ea5e9 0%,#6366f1 100%); }
  header h1 { margin:0; font-size:22px; color:#fff; }
  header p { margin:4px 0 0; font-size:13px; color:#e0f2fe; }
  nav { display:flex; gap:6px; padding:10px 24px; border-bottom:1px solid var(--line);
        background:var(--card); flex-wrap:wrap; }
  nav button { border:1px solid var(--line); background:transparent; color:var(--fg);
               padding:8px 16px; border-radius:8px; cursor:pointer; font-size:14px; }
  nav button.active { background:var(--acc); border-color:var(--acc); color:#0c4a6e; font-weight:600; }
  main { padding:20px 24px; max-width:1200px; margin:0 auto; }
  section.tab { display:none; } section.tab.active { display:block; }
  .card { background:var(--card); border:1px solid var(--line); border-radius:12px;
          padding:16px 18px; margin-bottom:16px; }
  label { font-size:13px; color:#94a3b8; display:block; margin:8px 0 4px; }
  input[type=text], input[type=number], textarea, select {
    width:100%; padding:9px 11px; border-radius:8px; border:1px solid var(--line);
    background:#0b1220; color:var(--fg); font-size:14px; }
  textarea { min-height:120px; font-family:Consolas,monospace; }
  .row { display:flex; gap:10px; flex-wrap:wrap; align-items:flex-end; }
  .row > * { flex:1; min-width:140px; }
  .row input, .row select { width:100%; }
  button.go { background:var(--acc); color:#0c4a6e; border:none; padding:10px 22px;
              border-radius:8px; font-size:14px; font-weight:600; cursor:pointer; }
  button.go:hover { filter:brightness(1.1); }
  table { width:100%; border-collapse:collapse; font-size:13px; margin-top:8px; }
  th, td { border:1px solid var(--line); padding:7px 9px; text-align:left; vertical-align:top; }
  th { background:#0b1220; color:#94a3b8; font-weight:600; white-space:nowrap; }
  a { color:var(--acc); text-decoration:none; } a:hover { text-decoration:underline; }
  .ok { color:var(--ok); } .warn { color:var(--warn); } .err { color:var(--err); }
  .muted { color:#64748b; font-size:12px; }
  .grid2 { display:grid; grid-template-columns:1fr 1fr; gap:14px; }
  @media (max-width:900px){ .grid2{grid-template-columns:1fr;} }
  .tag { display:inline-block; background:#0b1220; border:1px solid var(--line);
         border-radius:6px; padding:1px 7px; margin:1px; font-size:12px; }
  .busy { opacity:.5; pointer-events:none; }
  .errbox { background:rgba(248,113,113,.12); border:1px solid var(--err);
            color:var(--err); padding:10px 14px; border-radius:8px; margin-top:10px; }
  .best { background:rgba(52,211,153,.08); }
  .mini { background:transparent; border:1px solid var(--line); color:var(--fg);
          border-radius:6px; cursor:pointer; padding:2px 9px; font-size:12px; }
  .mini:hover { border-color:var(--acc); color:var(--acc); }
</style>
</head>
<body>
<header>
  <h1>🔍 元器件检索与比价 Agent</h1>
  <p>输入型号 / C 编号 / 参数 → 直达采购链接（立创商城·LCSC·嘉立创），多商城价格比对，BOM 批量报价</p>
</header>
<nav id="nav">
  <button data-tab="search" class="active">🔎 检索</button>
  <button data-tab="part">📦 料号查询</button>
  <button data-tab="compare">⚖️ 价格比对</button>
  <button data-tab="sub">⚡ 替代料</button>
  <button data-tab="resolve">🔀 型号解析</button>
  <button data-tab="params">🧬 参数检索</button>
  <button data-tab="bom">📋 BOM 报价</button>
  <button data-tab="fav">⭐ 收藏</button>
  <button data-tab="hist">🕘 历史</button>
</nav>
<main>

<section class="tab active" id="tab-search">
  <div class="card">
    <div class="row">
      <input type="text" id="s-q" placeholder="关键词/型号，如 stm32f103c8t6、LDO 3.3V SOT-23" value="stm32">
      <select id="s-source">
        <option value="lceda">立创商城 (LCEDA)</option>
        <option value="lcsc">LCSC 国际站</option>
        <option value="jlc">嘉立创 SMT</option>
      </select>
      <div style="flex:0 0 150px">
        <label for="s-limit" style="margin:0 0 4px">返回条数（1-50）</label>
        <input type="number" id="s-limit" value="10" min="1" max="50">
      </div>
      <button class="go" id="s-go">检索</button>
    </div>
    <div class="muted" style="margin-top:6px">多源并发检索。返回条数=10 时，"stm32" 会列出 10 种不同型号；设成 1 则只显示最匹配的 1 条。</div>
  </div>
  <div id="r-search"></div>
</section>

<section class="tab" id="tab-part">
  <div class="card">
    <div class="row">
      <input type="text" id="p-id" placeholder="C 编号或厂商型号，如 C8734 / STM32F103C8T6">
      <input type="text" id="p-qty" placeholder="采购数量(逗号分隔)，如 1,100,1000">
      <button class="go" id="p-go">查询</button>
    </div>
    <div class="muted" style="margin-top:6px">同一料号跨 立创/LCSC/嘉立创 的价格·库存·参数·替代料（可配 Mouser/DigiKey）。</div>
  </div>
  <div id="r-part"></div>
</section>

<section class="tab" id="tab-compare">
  <div class="card">
    <div class="row">
      <input type="text" id="c-id" placeholder="料号，如 STM32F103C8T6">
      <input type="text" id="c-qtys" value="1,10,100,1000" placeholder="数量档位">
      <label style="flex:0 0 auto; display:flex; align-items:center; gap:6px">
        <input type="checkbox" id="c-force" style="width:auto"> USD折CNY同表对比
      </label>
      <button class="go" id="c-go">比对</button>
    </div>
    <div class="muted" style="margin-top:6px">同数量对齐的阶梯价表格 + 各币种最低价供应商，购买链接直达。</div>
  </div>
  <div id="r-compare"></div>
</section>

<section class="tab" id="tab-sub">
  <div class="card">
    <div class="row">
      <input type="text" id="u-id" placeholder="主料 C 号或型号，如 C8734 / STM32F103C8T6">
      <input type="text" id="u-qty" value="1,10,100,1000" placeholder="数量档位">
      <label style="flex:0 0 auto; display:flex; align-items:center; gap:6px">
        <input type="checkbox" id="u-force" style="width:auto"> USD折CNY同表对比
      </label>
      <button class="go" id="u-go">找替代料</button>
    </div>
    <div class="muted" style="margin-top:6px">输入主料 → 列出官方替代料（型号/品牌/封装）并跨源比价，标出每个采购数量的最低价与直达购买链接。主料缺货或太贵时找可替换件。</div>
  </div>
  <div id="r-sub"></div>
</section>

<section class="tab" id="tab-resolve">
  <div class="card">
    <div class="row">
      <input type="text" id="v-id" placeholder="厂商型号，如 STM32F103C8T6">
      <input type="text" id="v-qty" placeholder="数量档位(可选)，如 1,100,1000">
      <input type="number" id="v-limit" value="8" min="1" max="30" style="flex:0 0 130px">
      <button class="go" id="v-go">解析型号</button>
    </div>
    <div class="muted" style="margin-top:6px">把型号展开为全部 C 号变体（同一芯片的不同包装/封装 + 同系列国产兼容料），每个变体附封装/库存/跨源最低价与购买链接；开发板/评估板归入“相关”。</div>
  </div>
  <div id="r-resolve"></div>
</section>

<section class="tab" id="tab-params">
  <div class="card">
    <div class="row">
      <input type="text" id="m-q" placeholder="型号/关键词，如 STM32F103 或 单片机">
    </div>
    <label>参数条件（每行一个：Key=Value，支持 &gt;=、&lt;=；中文/缩写均可，如 内核=Cortex-M3、IO口数量&gt;=25、串口&gt;=3、封装=LQFP-48）</label>
    <textarea id="m-require" placeholder="CPU Core=Cortex-M3&#10;串口&gt;=3&#10;Number of I/O&gt;=25"></textarea>
    <div class="row" style="margin-top:8px">
      <input type="number" id="m-limit" value="8" min="1" max="30">
      <button class="go" id="m-go">筛选</button>
    </div>
  </div>
  <div class="muted" style="margin-bottom:10px">先按关键词取候选，再用 LCSC 结构化参数表过滤命中项。</div>
  <div id="r-params"></div>
</section>

<section class="tab" id="tab-bom">
  <div class="card">
    <label>粘贴 BOM（从 Excel/CSV 直接复制粘贴即可，列：料号,数量,位号；表头可选，如 mpn,qty,refs）</label>
    <textarea id="b-text" placeholder="型号,数量,位号&#10;STM32F103C8T6,100,U1&#10;AMS1117-3.3,20,U2&#10;C8734,40,U3"></textarea>
    <div class="row" style="margin-top:10px">
      <input type="file" id="b-file" accept=".xlsx,.xlsm,.csv,.txt" style="flex:2">
      <label style="flex:0 0 auto; display:flex; align-items:center; gap:6px">
        <input type="checkbox" id="b-plan" style="width:auto"> 最优采购计划(每行选最低价供应商)
      </label>
      <button class="go" id="b-load" style="flex:0 0 auto;background:#475569">📂 读取文件报价</button>
      <button class="go" id="b-go" style="flex:0 0 auto">批量报价</button>
    </div>
    <div class="muted" style="margin-top:6px">.xlsx/.csv/.txt 可直接上传；粘贴 Excel 复制内容自动按 Tab 解析。料号写 C 号（如 C8734）或完整型号+封装报价最准；含糊型号会列出候选供选择。</div>
  </div>
  <div id="r-bom"></div>
</section>

<section class="tab" id="tab-fav">
  <div class="card">
    <div class="row">
      <input type="text" id="f-id" placeholder="收藏料号：C 编号或型号，如 C8734 / STM32F103C8T6">
      <input type="text" id="f-note" placeholder="备注（可选），如 主力MCU">
      <button class="go" id="f-add">⭐ 收藏</button>
    </div>
    <div class="row" style="margin-top:8px">
      <input type="text" id="f-qty" value="1,100,1000" placeholder="刷新数量档位(逗号分隔)">
      <button class="go" id="f-refresh">🔄 刷新实时价格</button>
    </div>
    <div class="muted" style="margin-top:6px">收藏自动保存价格/库存/购买链接快照到 ~/.comphunter（可配 COMPHUNTER_DATA_DIR 改目录）；下次打开直接看，也可一键并发刷新实时价。</div>
  </div>
  <div id="r-fav"></div>
</section>

<section class="tab" id="tab-hist">
  <div class="card">
    <div class="row">
      <input type="text" id="h-kinds" placeholder="类型过滤，如 search,part（留空=全部）">
      <input type="number" id="h-limit" value="20" min="1" max="200">
      <button class="go" id="h-go">查看</button>
      <button class="go" id="h-clear" style="background:#475569">🗑 清空</button>
    </div>
    <div class="muted" style="margin-top:6px">检索/料号查询/比价/参数/BOM 都会自动记录（浏览器里操作同样记日志），方便复用上次检索条件。</div>
  </div>
  <div id="r-hist"></div>
</section>

</main>
<script>
"use strict";
const $ = id => document.getElementById(id);
const nav = $("nav");
nav.addEventListener("click", e => {
  const b = e.target.closest("button[data-tab]"); if (!b) return;
  document.querySelectorAll("nav button").forEach(x=>x.classList.remove("active"));
  document.querySelectorAll("section.tab").forEach(x=>x.classList.remove("active"));
  b.classList.add("active"); $("tab-"+b.dataset.tab).classList.add("active");
  if(b.dataset.tab==="fav") renderFav();
  if(b.dataset.tab==="hist") renderHist();
});
async function api(path, params, body){
  const url = "/api/"+path+(params?"?"+new URLSearchParams(params):"");
  const opt = body!==undefined ? {method:"POST", headers:{"Content-Type":"text/plain; charset=utf-8"}, body} : {};
  const r = await fetch(url, opt);
  if(!r.ok) throw new Error("HTTP "+r.status);
  return await r.json();
}
function esc(v){ const d=document.createElement("div"); d.textContent=v==null?"":String(v); return d.innerHTML; }
function money(v){ return v==null ? "-" : Number(v).toFixed(2); }
function errBox(msg){ return '<div class="errbox">⚠️ ' + esc(msg) + "</div>"; }

/* ---------- 检索 ---------- */
$("s-go").onclick = async () => {
  const box = $("r-search"); box.innerHTML = '<span class="muted">检索中…</span>';
  try {
    const d = await api("search", {q:$("s-q").value, source:$("s-source").value, limit:$("s-limit").value});
    if(!d.records || !d.records.length){ box.innerHTML = errBox("无结果："+JSON.stringify(d.errors||{})); return; }
    let t = '<table><tr><th>源</th><th>C号</th><th>型号</th><th>品牌</th><th>封装</th><th>阶梯价</th><th>购买</th><th>收藏</th></tr>';
    for(const r of d.records){
      const pb = (r.price_breaks||[]).slice(0,5).map(b=>b.qty+"@"+b.price).join(" ");
      t += `<tr><td>${esc(r.source)}</td><td>${esc(r.sku)}</td><td>${esc(r.mpn)}</td>
        <td>${esc(r.brand)}</td><td>${esc(r.package)}</td><td>${esc(pb)}</td>
        <td>${r.url?`<a href="${esc(r.url)}" target="_blank" rel="noopener">直达购买 ↗</a>`:"-"}</td>
        <td><button class="mini" data-fav="${esc(r.sku)}">⭐</button></td></tr>`;
    }
    box.innerHTML = `<div class="muted">共 ${d.records.length} 条</div>` + t;
    box.querySelectorAll("button[data-fav]").forEach(b=>b.onclick=()=>quickFav(b.dataset.fav));
  } catch(e){ box.innerHTML = errBox(e.message); }
};

/* ---------- 料号查询 ---------- */
$("p-go").onclick = async () => {
  const box = $("r-part"); box.innerHTML = '<span class="muted">查询中…</span>';
  try {
    const d = await api("part", {id:$("p-id").value, qty:$("p-qty").value});
    if(!d.records || !d.records.length){ box.innerHTML = errBox("未找到："+JSON.stringify(d.errors||{})); return; }
    let t = '<table><tr><th>源</th><th>C号</th><th>型号</th><th>品牌</th><th>封装</th><th>库存</th><th>币种</th><th>采购价</th><th>手册</th><th>购买</th><th>收藏</th></tr>';
    for(const r of d.records){
      const aq = (r.at_qty||[]).map(a=>`${a.qty}个=${money(a.unit)}${esc(r.currency)}`).join(" ");
      t += `<tr><td>${esc(r.source)}</td><td>${esc(r.sku)}</td><td>${esc(r.mpn)}</td>
        <td>${esc(r.brand)}</td><td>${esc(r.package)}</td><td>${esc(r.stock)}</td>
        <td>${esc(r.currency)}<br><span class="muted">${esc(r.tax||"")}</span></td>
        <td>${esc(aq)}</td>
        <td>${r.datasheet?`<a href="${esc(r.datasheet)}" target="_blank" rel="noopener">PDF↗</a>`:"-"}</td>
        <td>${r.url?`<a href="${esc(r.url)}" target="_blank" rel="noopener">购买 ↗</a>`:"-"}</td>
        <td><button class="mini" data-fav="${esc(r.sku)}">⭐</button></td></tr>`;
    }
    box.innerHTML = t;
    box.querySelectorAll("button[data-fav]").forEach(b=>b.onclick=()=>quickFav(b.dataset.fav));
  } catch(e){ box.innerHTML = errBox(e.message); }
};

/* ---------- 价格比对 ---------- */
$("c-go").onclick = async () => {
  const box = $("r-compare"); box.innerHTML = '<span class="muted">比对中…</span>';
  try {
    const d = await api("compare", {id:$("c-id").value, qtys:$("c-qtys").value, force_cny:$("c-force").checked?"1":""});
    if(d.error){ box.innerHTML = errBox(d.error); return; }
    const qtys = Object.keys(d.winners||{});
    let t = '<table><tr><th>源/SKU</th><th>型号</th><th>币种</th>' + qtys.map(q=>`<th>${esc(q)}个</th>`).join("") + '<th>购买</th></tr>';
    for(const c of (d.columns||[])){
      const mark = c.estimate?"≈":"";
      t += `<tr><td>${esc(c.source)}/${esc(c.sku)}</td><td>${esc(c.mpn)}</td><td>${mark}${esc(c.currency)}</td>` +
           qtys.map(q=>{ const v=c.rows[q]; return `<td>${v==null?"-":money(v)}</td>`; }).join("") +
           `<td>${d.buy&&d.buy[c.source]?`<a href="${esc(d.buy[c.source].url)}" target="_blank" rel="noopener">购买 ↗</a>`:"-"}</td></tr>`;
    }
    t += "</table>";
    let w = "<h4>各数量最低价（各币种）</h4>";
    for(const q of qtys){
      for(const ww of (d.winners[q]||[])){
        const est = ww.estimate?"(估算)":"";
        w += `<div>${esc(q)}个：<b>${esc(ww.group_currency)} ${esc(ww.source)} ${esc(ww.sku)} ${money(ww.price)}</b> ${est} ` +
             `<a href="${esc(ww.url)}" target="_blank" rel="noopener">购买 ↗</a></div>`;
      }
    }
    box.innerHTML = t + w;
    if(d.errors&&d.errors.length) box.innerHTML += errBox(d.errors.join("; "));
  } catch(e){ box.innerHTML = errBox(e.message); }
};

/* ---------- 替代料比价 ---------- */
$("u-go").onclick = async () => {
  const box = $("r-sub"); box.innerHTML = '<span class="muted">解析替代料并跨源比价中（约数秒）…</span>';
  try {
    const d = await api("substitute", {id:$("u-id").value, qty:$("u-qty").value, force_cny:$("u-force").checked?"1":""});
    if(d.error){ box.innerHTML = errBox(d.error); return; }
    let h = `<div class="muted">主料 <b>${esc(d.query)}</b>，替代料 ${d.alternates.length} 个：${d.alternates.map(esc).join("、")||"（数据源未提供）"}</div>`;
    const altRows = (d.alternates||[]).map(c=>{
      const recs = ((d.substitutes||{})[c]||{}).records||[];
      const r0 = recs.find(r=>r.mpn)||recs[0];
      return `<tr><td>${esc(c)}</td><td>${esc(r0?r0.mpn:"未解析")}</td><td>${esc(r0?r0.brand:"-")}</td><td>${esc(r0?r0.package:"-")}</td></tr>`;
    }).join("");
    h += '<h4>替代料清单</h4><table><tr><th>C号</th><th>型号</th><th>品牌</th><th>封装</th></tr>' + altRows + "</table>";
    const comp = d.compare||{};
    const qtys = Object.keys(comp.winners||{});
    if(!qtys.length){ box.innerHTML = h + '<div class="muted">未取到价格记录。</div>'; return; }
    let t = `<h4>多源比价（数量档：${qtys.map(esc).join(" / ")}）</h4><table><tr><th>源/SKU</th><th>型号</th><th>币种</th>${qtys.map(q=>`<th>${esc(q)}个</th>`).join("")}<th>购买</th></tr>`;
    for(const c of (comp.columns||[])){
      const mark = c.estimate?"≈":"";
      t += `<tr><td>${esc(c.source)}/${esc(c.sku)}</td><td>${esc(c.mpn)}</td><td>${mark}${esc(c.currency)}</td>` +
           qtys.map(q=>{ const v=c.rows[q]; return `<td>${v==null?"-":money(v)}</td>`; }).join("") +
           `<td>${c.url?`<a href="${esc(c.url)}" target="_blank" rel="noopener">购买 ↗</a>`:"-"}</td></tr>`;
    }
    t += "</table>";
    let w = "<h4>各数量最低价（各币种）</h4>";
    for(const q of qtys){
      for(const ww of (comp.winners[q]||[])){
        w += `<div>${esc(q)}个：<b>${esc(ww.group_currency)} ${esc(ww.source)} ${esc(ww.sku)} ${money(ww.price)}</b> ${ww.estimate?"(估算)":""} ` +
             `<a href="${esc(ww.url)}" target="_blank" rel="noopener">购买 ↗</a></div>`;
      }
    }
    box.innerHTML = h + t + w;
    if(comp.errors&&comp.errors.length) box.innerHTML += errBox(comp.errors.join("; "));
  } catch(e){ box.innerHTML = errBox(e.message); }
};

/* ---------- 型号解析 ---------- */
$("v-go").onclick = async () => {
  const box = $("r-resolve"); box.innerHTML = '<span class="muted">解析型号变体中（约数秒）…</span>';
  try {
    const d = await api("resolve", {mpn:$("v-id").value, qty:$("v-qty").value, limit:$("v-limit").value});
    if(d.error){ box.innerHTML = errBox(d.error); return; }
    const vs = d.variants||[];
    if(!vs.length){ box.innerHTML = errBox("未找到变体：" + JSON.stringify(d.errors||{})); return; }
    let t = '<table><tr><th>C号</th><th>型号</th><th>品牌</th><th>封装</th><th>库存</th><th>最低价(各币种)</th><th>购买</th></tr>';
    for(const v of vs){
      const recs = v.records||[];
      let prices = "";
      const byCur = {};
      for(const r of recs){
        const aq = (r.at_qty||[])[0];
        if(aq && aq.unit!=null) byCur[r.currency] = byCur[r.currency]==null?aq.unit:Math.min(byCur[r.currency], aq.unit);
      }
      prices = Object.entries(byCur).map(([c,p])=>`<span class="tag">${esc(c)} ${money(p)}</span>`).join(" ") || '<span class="muted">-</span>';
      const url = recs[0]&&recs[0].url||"";
      const sku = vs.map(x=>x.sku); // noop keep simple
      t += `<tr><td>${esc(v.sku)}</td><td>${esc(v.mpn)}</td><td>${esc(v.brand||"")}</td>
        <td>${esc(v.package||"")}</td><td>${esc(v.stock==null?"":v.stock)}</td><td>${prices}</td>
        <td>${url?`<a href="${esc(url)}" target="_blank" rel="noopener">购买 ↗</a>`:"-"}</td></tr>`;
    }
    t += "</table>";
    let rel = "";
    if(d.related&&d.related.length){
      rel = '<div style="margin-top:8px"><h4>相关（开发板/评估板等）</h4>' +
        d.related.slice(0,6).map(x=>`<span class="tag">${esc(x.sku)} ${esc(x.mpn||"")} ${esc(x.brand||"")}</span>`).join(" ") + "</div>";
    }
    box.innerHTML = `<div class="muted">型号 <b>${esc(d.query)}</b> 共 ${vs.length} 个 C 号变体</div>` + t + rel;
    if(d.errors&&Object.keys(d.errors).length) box.innerHTML += errBox(JSON.stringify(d.errors));
  } catch(e){ box.innerHTML = errBox(e.message); }
};

/* ---------- 参数检索 ---------- */
$("m-go").onclick = async () => {
  const box = $("r-params"); box.innerHTML = '<span class="muted">筛选中…</span>';
  try {
    const d = await api("params", {q:$("m-q").value, require:$("m-require").value, limit:$("m-limit").value});
    if(!d.records || !d.records.length){
      let msg = "无命中项。";
      if(d.unmatched && d.unmatched.length) msg += " 候选 " + d.unmatched.length + " 项参数不满足。";
      box.innerHTML = errBox(msg + " " + JSON.stringify(d.errors||{})); return;
    }
    let t = '<table><tr><th>源</th><th>C号</th><th>型号</th><th>品牌</th><th>封装</th><th>关键参数</th><th>价格</th><th>购买</th></tr>';
    for(const r of d.records){
      const ps = Object.entries(r.params||{}).slice(0,6).map(([k,v])=>`<span class="tag">${esc(k)}=${esc(v)}</span>`).join(" ");
      const pb = (r.price_breaks||[]).slice(0,3).map(b=>b.qty+"@"+b.price).join(" ");
      t += `<tr><td>${esc(r.source)}</td><td>${esc(r.sku)}</td><td>${esc(r.mpn)}</td>
        <td>${esc(r.brand)}</td><td>${esc(r.package)}</td><td>${ps}</td>
        <td>${esc(pb)}<br>${esc(r.currency)}</td>
        <td>${r.url?`<a href="${esc(r.url)}" target="_blank" rel="noopener">购买 ↗</a>`:"-"}</td></tr>`;
    }
    box.innerHTML = `<div class="muted">命中 ${d.records.length} 项</div>` + t;
    if(d.unmatched && d.unmatched.length){
      const u = d.unmatched.slice(0,5).map(x=>
        `<div class="tag">${esc(x.sku)} ${esc(x.mpn)} 不含要求参数</div>`).join(" ");
      box.innerHTML += `<div style="margin-top:10px"><span class="muted">参数不满足的候选：</span>${u}</div>`;
    }
  } catch(e){ box.innerHTML = errBox(e.message); }
};

/* ---------- 收藏 ---------- */
async function quickFav(id){
  try {
    const d = await api("favorite/add", {id});
    alert(d.created ? ("已收藏 " + id) : ("已在收藏中：" + id));
  } catch(e){ alert("收藏失败：" + e.message); }
}
async function renderFav(){
  const box = $("r-fav"); box.innerHTML = '<span class="muted">加载中…</span>';
  try {
    const d = await api("favorites");
    const favs = d.favorites||[];
    if(!favs.length){ box.innerHTML = '<div class="muted">暂无收藏。在检索/料号查询结果里点 ⭐，或在下方输入料号点“⭐ 收藏”。</div>'; return; }
    let t = '<table><tr><th>ID</th><th>型号</th><th>品牌</th><th>封装</th><th>参考单价</th><th>币种</th><th>库存</th><th>备注</th><th>操作</th></tr>';
    for(const e of favs){
      t += `<tr><td>${esc(e.id)}</td>
        <td>${e.url?`<a href="${esc(e.url)}" target="_blank" rel="noopener">${esc(e.mpn||e.id)} ↗</a>`:esc(e.mpn||"-")}</td>
        <td>${esc(e.brand||"")}</td><td>${esc(e.package||"")}</td>
        <td>${e.price1==null?"-":money(e.price1)}</td><td>${esc(e.currency||"")}</td>
        <td>${esc(e.stock==null?"":e.stock)}</td><td>${esc(e.note||"")}</td>
        <td><button class="mini" data-rm="${esc(e.id)}">🗑 删除</button></td></tr>`;
    }
    box.innerHTML = t;
    box.querySelectorAll("button[data-rm]").forEach(b=>b.onclick=async ()=>{
      try { await api("favorite/remove", {id:b.dataset.rm}); renderFav(); }
      catch(e){ alert(e.message); }
    });
  } catch(e){ box.innerHTML = errBox(e.message); }
}
$("f-add").onclick = async () => {
  const id = $("f-id").value.trim(); if(!id){ alert("请输入料号"); return; }
  const btn = $("f-add"); btn.disabled = true; btn.textContent = "收藏中…";
  try {
    const d = await api("favorite/add", {id, note:$("f-note").value});
    if(d.created){ $("f-id").value = ""; $("f-note").value = ""; }
    else alert("已在收藏中：" + id);
    renderFav();
  } catch(e){ alert("收藏失败：" + e.message); renderFav(); }
  finally { btn.disabled = false; btn.textContent = "⭐ 收藏"; }
};
$("f-refresh").onclick = async () => {
  const btn = $("f-refresh"), box = $("r-fav");
  btn.disabled = true; btn.textContent = "刷新中…";
  box.innerHTML = '<span class="muted">并发刷新各收藏实时价（约数秒）…</span>';
  try {
    const d = await api("favorites/prices", {qty:$("f-qty").value});
    const qtys = d.qtys||[1]; const rows = d.rows||[];
    if(!rows.length){ box.innerHTML = '<div class="muted">暂无收藏。</div>'; return; }
    let t = '<table><tr><th>收藏</th><th>源</th><th>SKU/型号</th><th>币种</th>' +
            qtys.map(q=>`<th>${esc(q)}个</th>`).join("") + '<th>库存</th><th>购买</th></tr>';
    for(const row of rows){
      const fav = row.favorite||{}; const recs = row.records||[];
      if(!recs.length){
        t += `<tr><td>${esc(fav.id)}</td><td colspan="99" class="err">未取到价格：${esc(JSON.stringify(row.errors||{}))}</td></tr>`;
        continue;
      }
      recs.forEach((r,i)=>{
        const aqs = (r.at_qty||[]).map(a=>a.unit==null?"-":money(a.unit));
        t += `<tr>${i===0?`<td rowspan="${recs.length}">${fav.url?`<a href="${esc(fav.url)}" target="_blank" rel="noopener">${esc(fav.id)} ↗</a>`:esc(fav.id)}</td>`:""}
          <td>${esc(r.source)}</td><td>${esc(r.sku)} ${esc(r.mpn||"")}</td><td>${esc(r.currency)}</td>
          ${aqs.map(a=>`<td>${a}</td>`).join("")}
          <td>${esc(r.stock==null?"":r.stock)}</td>
          <td>${r.url?`<a href="${esc(r.url)}" target="_blank" rel="noopener">购买 ↗</a>`:"-"}</td></tr>`;
      });
    }
    box.innerHTML = t;
  } catch(e){ box.innerHTML = errBox(e.message); }
  finally { btn.disabled = false; btn.textContent = "🔄 刷新实时价格"; }
};

/* ---------- 查询历史 ---------- */
async function renderHist(){
  const box = $("r-hist"); box.innerHTML = '<span class="muted">加载中…</span>';
  try {
    const d = await api("history", {limit:$("h-limit").value, kinds:$("h-kinds").value});
    const es = d.entries||[];
    if(!es.length){ box.innerHTML = '<div class="muted">暂无历史记录。</div>'; return; }
    let t = '<table><tr><th>时间</th><th>类型</th><th>查询词</th><th>详情</th></tr>';
    for(const e of es){
      const ex = e.extra||{};
      let detail = ex.source ? ("源="+ex.source) : "";
      if(ex.qty) detail += (detail?"　":"") + "数量=" + ex.qty;
      if(ex.lines) detail += (detail?"　":"") + "行数=" + ex.lines;
      t += `<tr><td>${esc(e.ts)}</td><td>${esc(e.kind)}</td><td>${esc(e.query)}</td><td>${esc(detail)}</td></tr>`;
    }
    const counts = Object.entries(d.counts||{}).map(([k,v])=>`${esc(k)}=${v}`).join("　");
    box.innerHTML = `<div class="muted">共 ${es.length} 条${counts?"　|　"+counts:""}</div>` + t;
  } catch(e){ box.innerHTML = errBox(e.message); }
}
$("h-go").onclick = renderHist;
$("h-clear").onclick = async () => {
  if(!confirm("确定清空全部查询历史？")) return;
  try { await api("history/clear"); renderHist(); }
  catch(e){ alert("清空失败：" + e.message); }
};

/* ---------- BOM 报价 ---------- */
function renderBom(d, box){
  if(d.error){ box.innerHTML = errBox(d.error==="empty"?"请先粘贴 BOM 文本或选择文件":d.error); return; }
  const rows = d.rows||[];
  let t = '<table><tr><th>行</th><th>料号</th><th>解析型号(自动补全)</th><th>数量</th><th>位号</th><th>源</th><th>币种</th><th>单价</th><th>总额</th><th>购买</th></tr>';
  for(const r of rows){
    const res = r.resolved||{};
    const resCell = res.mpn
      ? esc(res.mpn) + (res.brand||res.package?`<br><span class="muted">${esc(res.brand||"")} ${esc(res.package||"")}</span>`:"")
      : '<span class="warn">未解析</span>';
    if(!r.picks || !r.picks.length){
      t += `<tr><td>${r.line}</td><td>${esc(r.ident)}</td><td>${resCell}</td><td>${r.qty}</td><td>${esc(r.refs||"")}</td><td colspan="5" class="err">未解析</td></tr>`;
      continue;
    }
    for(const pk of r.picks){
      t += `<tr><td>${r.line}</td><td>${esc(r.ident)}</td><td>${resCell}</td><td>${r.qty}</td><td>${esc(r.refs||"")}</td>
        <td>${esc(pk.source)}</td><td>${esc(pk.currency)}</td>
        <td>${money(pk.unit)}</td><td>${money(pk.total)}</td>
        <td>${pk.url?`<a href="${esc(pk.url)}" target="_blank" rel="noopener">购买 ↗</a>`:"-"}</td></tr>`;
    }
  }
  t += "</table>";
  let warn = "";
  for(const r of rows){
    if((!r.picks || !r.picks.length) && r.candidates && r.candidates.length){
      warn += `<div class="warn" style="margin:6px 0">⚠ 第 ${r.line} 行 <b>${esc(r.ident)}</b> 未精确匹配，候选：` +
        r.candidates.slice(0,8).map(x=>`<span class="tag">${esc(x.sku)} ${esc(x.mpn||"")} (${esc(x.brand||"")})</span>`).join(" ") +
        ` — 改用 C 号或完整型号+封装可精确报价。</div>`;
    }
  }
  let s = "<h4>供应商汇总（每行取该币种最低价的供应商）</h4>";
  for(const x of (d.summary.by_supplier||[])){
    s += `<div>${esc(x.source)} ${esc(x.currency)}：${x.lines} 行 / ${x.qty} pcs，合计 <b>${money(x.total)} ${esc(x.currency)}</b> ` +
         (x.url?`<a href="${esc(x.url)}" target="_blank" rel="noopener">直达 ↗</a>`:"") + "</div>";
  }
  let p = "";
  if(d.plan){
    const pl = d.plan;
    p = `<h4>最优采购计划（首选币种 ${esc(pl.prefer)}，每行取该币种总价最低供应商）</h4>`;
    p += '<table><tr><th>行</th><th>料号</th><th>数量</th><th>采购源</th><th>币种</th><th>单价</th><th>合计</th><th>购买</th></tr>';
    for(const L of (pl.lines||[])){
      const ch = L.chosen;
      if(!ch){ p += `<tr><td>${L.line}</td><td>${esc(L.ident)}</td><td>${L.qty}</td><td colspan="5" class="err">无报价</td></tr>`; continue; }
      p += `<tr><td>${L.line}</td><td>${esc(L.ident)}</td><td>${L.qty}</td>
        <td>${esc(ch.source)}/${esc(ch.sku)}</td><td>${esc(ch.currency)}</td>
        <td>${money(ch.unit)}</td><td><b>${money(ch.total)}</b></td>
        <td>${ch.url?`<a href="${esc(ch.url)}" target="_blank" rel="noopener">购买 ↗</a>`:"-"}</td></tr>`;
    }
    p += "</table>";
    for(const x of (pl.by_supplier||[])){
      p += `<div>${esc(x.source)} ${esc(x.currency)}：${x.lines} 行 / ${x.qty} pcs，合计 <b>${money(x.total)} ${esc(x.currency)}</b> ` +
           (x.url?`<a href="${esc(x.url)}" target="_blank" rel="noopener">直达 ↗</a>`:"") + "</div>";
    }
    p += `<div>💰 采购计划总价：<b style="color:var(--ok)">${money(pl.total)} ${esc(pl.prefer)}</b></div>`;
  }
  box.innerHTML = `<div class="muted">共 ${rows.length} 行${d._fmt==="xlsx"?"（来源：Excel 文件）":""}</div>` + t + warn + s + p +
    '<div class="muted" style="margin-top:8px">说明：CNY 为立创含税价，USD 为不含税价；不同币种未折算，不直接比较。C 号/完整型号会自动补全精确型号。</div>';
}
async function bomQuote(payload){
  const box = $("r-bom"); box.innerHTML = '<span class="muted">批量报价中（多源并发，约数秒）…</span>';
  const params = $("b-plan").checked ? {plan:"1", plan_currency:"CNY"} : undefined;
  try {
    const d = await api("bom", params, payload);
    renderBom(d, box);
  } catch(e){ box.innerHTML = errBox(e.message); }
}
$("b-go").onclick = () => bomQuote($("b-text").value);
$("b-load").onclick = () => {
  const f = ($("b-file").files||[])[0];
  if(!f){ alert("请先选择 .xlsx/.csv/.txt 文件"); return; }
  if(/[.]xlsx$|[.]xlsm$/i.test(f.name)){
    const rd = new FileReader();
    rd.onload = () => bomQuote(new Uint8Array(rd.result));
    rd.onerror = () => alert("文件读取失败");
    rd.readAsArrayBuffer(f);
  } else {
    const rd = new FileReader();
    rd.onload = () => { $("b-text").value = rd.result; bomQuote(rd.result); };
    rd.onerror = () => alert("文件读取失败");
    rd.readAsText(f, "utf-8");
  }
};
</script>
</body>
</html>
"""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="comphunter webui", description="启动 Web UI")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    args = ap.parse_args(argv)
    return cmd_webui(args)


if __name__ == "__main__":
    sys.exit(main())
