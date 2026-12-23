"""comphunter Web UI：零依赖（stdlib http.server）中文单页界面。

功能 Tab：检索 / 料号查询 / 价格比对 / 参数检索 / BOM 批量报价。
数据接口：/api/search /api/part /api/compare /api/params /api/bom
复用 CLI 共享引擎（resolve_part / by_params / compare / quote_bom）。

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
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .cli import DEFAULTS, resolve_part
from .compare import DEFAULT_USD_CNY, compare
from .search import by_params, search as search_all
from .bom import parse_bom, quote_bom

PAGE = None


def _esc(v):
    return html.escape(str(v)) if v is not None else ""


# ----------------------------------------------------------------------------
# API handlers（返回可 JSON 序列化的 dict/list）
# ----------------------------------------------------------------------------

def _api_search(q: dict) -> dict:
    kw = (q.get("q") or "").strip()
    src = (q.get("source") or "lceda").strip()
    limit = min(int(q.get("limit") or 10), 50)
    return search_all(kw, sources=[src], limit=limit)


def _api_part(q: dict) -> dict:
    ident = (q.get("id") or "").strip()
    qtys = [int(x) for x in re_split_int(q.get("qty"))]
    return resolve_part(ident, None, qtys)


def _api_compare(q: dict) -> dict:
    ident = (q.get("id") or "").strip()
    qtys = [int(x) for x in re_split_int(q.get("qtys"))] or [1, 10, 100, 1000]
    force = (q.get("force_cny") or "").lower() in ("1", "true", "yes", "on")
    out = resolve_part(ident, None, [])
    records = out.get("records") or []
    if not records:
        return {"query": ident, "error": "no priced records", "errors": out.get("errors", {})}
    result = compare(records, qtys, usd_cny=DEFAULT_USD_CNY, force_cny=force)
    result["buy"] = {r["source"]: {"sku": r.get("sku"), "url": r.get("url")}
                     for r in records}
    return result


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
    return by_params(kw, conds, limit=limit)


def _api_bom(q: dict, raw_body: bytes = b"") -> dict:
    text = (q.get("text") or "").strip()
    if not text and raw_body:
        text = raw_body.decode("utf-8", "replace").strip()
    if not text:
        return {"error": "empty", "summary": {"lines": 0, "by_supplier": [], "by_currency_best": []},
                "rows": [], "errors": {}}
    rows = parse_bom(text)
    if not rows:
        return {"error": "no rows", "summary": {"lines": 0, "by_supplier": [], "by_currency_best": []},
                "rows": [], "errors": {}}
    result = quote_bom(rows)
    result["_input_rows"] = len(rows)
    return result


def re_split_int(s: str):
    import re
    if not s:
        return []
    return [x for x in re.split(r"[,，;；\s]+", str(s)) if x]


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
            if path == "/api/params":
                return self._send_json(_api_params(query))
            if path == "/api/bom":
                return self._send_json(_api_bom(query))
            if path == "/api/health":
                return self._send_json({"ok": True, "service": "comphunter", "sources": DEFAULTS})
            self._send_json({"error": "not found"}, 404)
        except Exception as e:  # noqa: BLE001
            self._send_json({"error": type(e).__name__, "message": str(e)}, 500)

    def do_POST(self):  # noqa: N802
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path == "/api/bom":
            body = self._read_body()
            # 支持 urlencoded 表单(text=...) 或原始文本
            q = {}
            if body:
                try:
                    dec = body.decode("utf-8")
                    if dec.lstrip().startswith("{"):
                        q = json.loads(dec)
                    elif "=" in dec:
                        q = {k: v[0] for k, v in
                             urllib.parse.parse_qs(dec).items()}
                    else:
                        q = {"text": dec}
                except Exception:  # noqa: BLE001
                    q = {"text": body.decode("utf-8", "replace")}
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
  <button data-tab="params">🧬 参数检索</button>
  <button data-tab="bom">📋 BOM 报价</button>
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
    <label>粘贴 BOM（CSV/TSV，列：料号,数量,位号；表头可选，如 mpn,qty,refs）</label>
    <textarea id="b-text" placeholder="型号,数量,位号&#10;STM32F103C8T6,100,U1&#10;AMS1117-3.3,20,U2&#10;C8734,40,U3"></textarea>
    <button class="go" id="b-go" style="margin-top:10px">批量报价</button>
    <div class="muted" style="margin-top:6px">按行取每料号多源最低价，汇总各供应商总额（分币种，不混比）。</div>
  </div>
  <div id="r-bom"></div>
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
    let t = '<table><tr><th>源</th><th>C号</th><th>型号</th><th>品牌</th><th>封装</th><th>阶梯价</th><th>购买</th></tr>';
    for(const r of d.records){
      const pb = (r.price_breaks||[]).slice(0,5).map(b=>b.qty+"@"+b.price).join(" ");
      t += `<tr><td>${esc(r.source)}</td><td>${esc(r.sku)}</td><td>${esc(r.mpn)}</td>
        <td>${esc(r.brand)}</td><td>${esc(r.package)}</td><td>${esc(pb)}</td>
        <td>${r.url?`<a href="${esc(r.url)}" target="_blank" rel="noopener">直达购买 ↗</a>`:"-"}</td></tr>`;
    }
    box.innerHTML = `<div class="muted">共 ${d.records.length} 条</div>` + t;
  } catch(e){ box.innerHTML = errBox(e.message); }
};

/* ---------- 料号查询 ---------- */
$("p-go").onclick = async () => {
  const box = $("r-part"); box.innerHTML = '<span class="muted">查询中…</span>';
  try {
    const d = await api("part", {id:$("p-id").value, qty:$("p-qty").value});
    if(!d.records || !d.records.length){ box.innerHTML = errBox("未找到："+JSON.stringify(d.errors||{})); return; }
    let t = '<table><tr><th>源</th><th>C号</th><th>型号</th><th>品牌</th><th>封装</th><th>库存</th><th>币种</th><th>采购价</th><th>手册</th><th>购买</th></tr>';
    for(const r of d.records){
      const aq = (r.at_qty||[]).map(a=>`${a.qty}个=${money(a.unit)}${esc(r.currency)}`).join(" ");
      t += `<tr><td>${esc(r.source)}</td><td>${esc(r.sku)}</td><td>${esc(r.mpn)}</td>
        <td>${esc(r.brand)}</td><td>${esc(r.package)}</td><td>${esc(r.stock)}</td>
        <td>${esc(r.currency)}<br><span class="muted">${esc(r.tax||"")}</span></td>
        <td>${esc(aq)}</td>
        <td>${r.datasheet?`<a href="${esc(r.datasheet)}" target="_blank" rel="noopener">PDF↗</a>`:"-"}</td>
        <td>${r.url?`<a href="${esc(r.url)}" target="_blank" rel="noopener">购买 ↗</a>`:"-"}</td></tr>`;
    }
    box.innerHTML = t;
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

/* ---------- BOM 报价 ---------- */
$("b-go").onclick = async () => {
  const box = $("r-bom"); box.innerHTML = '<span class="muted">批量报价中（多源并发，约数秒）…</span>';
  try {
    const d = await api("bom", null, $("b-text").value);
    if(d.error){ box.innerHTML = errBox(d.error==="empty"?"请先粘贴 BOM 文本":d.error); return; }
    const rows = d.rows||[];
    let t = '<table><tr><th>行</th><th>料号</th><th>数量</th><th>位号</th><th>源</th><th>币种</th><th>单价</th><th>总额</th><th>购买</th></tr>';
    for(const r of rows){
      if(!r.picks || !r.picks.length){
        t += `<tr><td>${r.line}</td><td>${esc(r.ident)}</td><td>${r.qty}</td><td>${esc(r.refs||"")}</td><td colspan="5" class="err">未解析</td></tr>`;
        continue;
      }
      for(const pk of r.picks){
        t += `<tr><td>${r.line}</td><td>${esc(r.ident)}</td><td>${r.qty}</td><td>${esc(r.refs||"")}</td>
          <td>${esc(pk.source)}</td><td>${esc(pk.currency)}</td>
          <td>${money(pk.unit)}</td><td>${money(pk.total)}</td>
          <td>${pk.url?`<a href="${esc(pk.url)}" target="_blank" rel="noopener">购买 ↗</a>`:"-"}</td></tr>`;
      }
    }
    t += "</table>";
    let s = "<h4>供应商汇总（每行取该币种最低价的供应商）</h4>";
    for(const x of (d.summary.by_supplier||[])){
      s += `<div>${esc(x.source)} ${esc(x.currency)}：${x.lines} 行 / ${x.qty} pcs，合计 <b>${money(x.total)} ${esc(x.currency)}</b> ` +
           (x.url?`<a href="${esc(x.url)}" target="_blank" rel="noopener">直达 ↗</a>`:"") + "</div>";
    }
    box.innerHTML = `<div class="muted">共 ${rows.length} 行</div>` + t + s +
      '<div class="muted" style="margin-top:8px">说明：CNY 为立创含税价，USD 为不含税价；不同币种未折算，不直接比较。</div>';
  } catch(e){ box.innerHTML = errBox(e.message); }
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
