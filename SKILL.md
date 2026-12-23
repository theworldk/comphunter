---
name: comphunter
description: 元器件检索与比价 Agent：按型号/关键词检索元器件（如 STM32F103C8T6、"LDO 3.3V SOT-23"），按 C 编号/型号跨源查价格、库存、参数、数据手册，按结构化参数筛选（内核、IO 口数、封装、串口等），并做多商城价格比对，输出可直达的购买链接。Use when the user asks for a component's price, stock, datasheet, specs, LCSC C-code, a parts search, or a price comparison across distributors. 元器件检索、立创商城、嘉立创、价格比对、datasheet、参数选型。
---

# comphunter

全部数据来自 `comphunter` 包（Python 3 标准库，零安装）。先 `git clone https://github.com/theworldk/comphunter.git` 并在仓库根目录运行（或已通过 skill 安装器装为 skill 时，在 skill 目录内运行）：

```bash
py -m comphunter search  "<关键词/型号>" [--source lceda|lcsc|jlc|mouser|digikey] [--limit 10]
py -m comphunter part    <C号|型号> [更多 id...] [--sources lceda,lcsc,jlc,mouser,digikey] [--qty 1,100,1000]
py -m comphunter compare <C号|型号> [--qty 1,10,100,1000] [--force-cny] [--rate 7.2]
py -m comphunter substitute <C号|型号> [--qty 1,10,100,1000] [--force-cny] [--rate 7.2]
py -m comphunter resolve <厂商型号> [--qty 1,100] [--limit 8]
py -m comphunter params  <型号/关键词> --require "CPU Core=Cortex-M3" "Number of I/O>=30" "封装=LQFP-48"
py -m comphunter datasheet <C号|型号|PDF URL> [-o 输出目录]
py -m comphunter bom     <BOM文件|-|内联文本> [--sources ...] [--default-qty N] [--plan [--plan-currency CNY]]
py -m comphunter favorite <add|rm|list|show> [id] [--note 备注] [--qty 1,100,1000]
py -m comphunter history [--limit 20] [--kind search,part] [--clear]
py -m comphunter webui   [--port 8765] [--no-browser]
py -m comphunter check
```

Windows 也可以直接用 `bin\comphunter.cmd`。输出为 UTF-8，中文正常显示；`--json` 可输出结构化 JSON。

## 硬性规则

1. 凡报告的型号、价格、库存、参数，必须来自本次会话中 `comphunter` 命令的真实输出。禁止凭记忆编造、估算或"回忆"一个数字。命令说"无结果"就说无结果。
2. 报价格必须带**币种与含税口径**：`lceda` 为 CNY（含 13% 增值税，立创标价）；`lcsc`/`jlc`/`mouser`/`digikey` 为 USD（不含税）。未经用户要求不得折算汇率；折算必须标注"估算"，并说明用的汇率。
3. 搜索返回多个候选（不同型号/品牌/封装）时，列出并让用户选择，不要悄悄替用户挑一个。
4. 如实上报每个源的错误（"Mouser: 未配置 key"、"DigiKey: 上游失败"）。某个源失败 ≠ "无货"。
5. 给价格时带上 `fetched_at`（抓取时间）；价格每天在变。
6. 用户要"能买"时，必须给出可直达的购买 URL（`url` 字段），不能只给参数不给链接。

## 用哪个命令

| 需求 | 命令 |
| --- | --- |
| 按描述找元件（"10k 0402"、"LDO 3.3V SOT-23"）| `search`（默认 lceda：中文目录、CNY、覆盖最全）|
| 已知 C 号/型号查多源价格库存 | `part` |
| 按采购量算成本（MOQ/阶梯） | `part ... --qty N` → `at_qty[]`：`buy`/`unit`/`total`/`stock_ok` |
| 要规格参数 / 选型 | `part` → `params`（lcsc 结构化参数）；细节看 datasheet |
| **按参数筛选选型**（"Cortex-M3、IO≥30、LQFP-48、3 个 USART"）| `params`：先用关键词取候选，再用参数表过滤 |
| 多商城比价 | `compare`：同数量对齐、分币种给最低价 + 购买链接；`--force-cny` 按汇率折算 |
| **找替代料**（主料缺货/太贵）| `substitute <C号|型号>`：官方替代料清单 + 跨源比价，标出各数量最低价与购买链接 |
| **型号变体**（同一型号的 C 号全展开）| `resolve <厂商型号>`：不同包装/封装 + 同系列国产兼容料，各附封装/库存/最低价/购买链接 |
| 数据手册 | `datasheet` 下载 PDF 到本地，再读文件 |
| BOM 批量报价（整单多料号）| `bom`：CSV/TSV/**Excel(.xlsx)**/内联文本/stdin，逐行多源取价 + C 号自动补全精确型号 + 供应商汇总，`--json` 结构化输出 |
| BOM 最优采购计划 | `bom --plan [--plan-currency CNY|USD]`：每行在首选币种内选总价最低供应商，输出采购清单 + 按供应商汇总 + 计划总价 |
| 图形化界面 | `webui`：浏览器 Tab（检索/查询/比价/替代料/型号解析/参数/BOM/收藏/历史），购买链接可点击 |
| 收藏常用料号 | `favorite add <C号|型号> --note 备注`；`favorite show --qty 1,1000` 并发刷新实时价 |
| 复用检索/查价条件 | `history`：search/part/compare/params/datasheet/bom 自动记日志，`--kind` 过滤、`--clear` 清空 |

### params 中文参数名

`params` 支持中文/缩写参数名（自动映射到立创国际站参数表）：

- `封装=QFP-48`（匹配记录 package 字段）、`IO口数量>=30`、`串口`（→ Interface）、`内核=Cortex-M3`、`主频>=72MHz`、`供电电压=2V~3.6V`、`FLASH=64KB`、`工作温度=-40℃~+85℃`、`ADC=12bit` 等。
- 条件写法：`Key=值`（包含匹配）或 `Key>=N` / `Key<=N` / `Key>N` / `Key<N`（数值比较）。
- 命中项在 `records`（含价格与购买链接），参数不符的候选在 `unmatched`。

### 比价口径

`compare` 按同一采购数量对齐各源阶梯价，**分币种**出最低价（CNY 一行、USD 一行），避免直接把人民币和美元混比。
`--force-cny` 会把 USD 按 `--rate`（默认 7.2，或环境变量 `COMPHUNTER_USD_CNY`）折算成 CNY 后同表对比，输出标注"≈CNY 估算"。

### BOM 批量报价

`bom` 接受三种输入：**文件路径**（CSV/TSV/**Excel .xlsx/.xlsm**，UTF-8/GBK 自动识别；xlsx 用 zipfile+xml 零依赖解析，取第一个工作表，支持共享/内联字符串与数字单元格）、**短横线 `-`**（读 stdin）、**内联文本**（不是文件就当文本解析，从 Excel 复制粘贴的 Tab 分隔内容也能直接解析）。列名支持 `mpn/part/型号/料号/C号…`、`qty/数量`、`refs/位号`；无表头时按"一列=料号、两列=料号+数量"推断。

```bash
py -m comphunter bom "STM32F103C8T6,100`nAMS1117-3.3,20"          # 内联
py -m comphunter bom boms\清单.xlsx                               # Excel 文件
Get-Content boms\清单.csv | py -m comphunter bom -                # stdin
py -m comphunter bom boms\清单.xlsx --json                        # 文件+JSON
```

输出：每行跨源报价（`picks`，含 `unit/total/buy/url`），`best` 为**分币种**最低价，`summary.by_supplier` 为各供应商合计、`summary.by_currency_best` 为分币种最优组合总额。

**C 号/完整型号自动补全精确型号**：每行带 `resolved`（sku/mpn/brand/package）；文件只写 C 号（如 `C8734`）或完整型号+封装也能得到精确型号与跨源报价。**含糊型号不硬猜**：无法精确匹配时列出 `candidates` 候选（sku/mpn/brand）并提示改用 C 号，绝不悄悄替用户挑一个。同样遵循硬性规则——只报真实抓取结果，CNY/USD 不混比。

**`--plan` 最优采购计划**：`bom --plan` 在 `result["plan"]` 里返回 `{prefer, lines, by_supplier, total}`——每行在**首选币种**内取总价最低的供应商（该币种无报价则回退其他币种最低），`lines[].chosen` 是选定供应商的 source/sku/currency/unit/total/buy/url，`total` 为计划总价。给用户出"去哪个商城各买什么"的采购单时用这个，比逐行罗列所有报价更直接。

### 收藏与查询历史

数据存在 `~/.comphunter`（`favorites.json` 收藏 + `history.jsonl` 历史日志，追加式写入），可用环境变量 `COMPHUNTER_DATA_DIR` 改目录。所有读写失败都静默降级，绝不影响检索主流程。

```bash
py -m comphunter favorite add C8734 --note 主力MCU   # 收藏并自动抓当前价格/库存/购买链接快照
py -m comphunter favorite add STM32F030F4P6TR        # 收藏型号也可以（自动解析 C 号）
py -m comphunter favorite list                       # 表格：ID/型号/品牌/封装/参考价/币种/库存/备注 + 购买链接
py -m comphunter favorite show --qty 1,100,1000      # 并发刷新全部收藏的实时价格，顺便更新快照
py -m comphunter favorite rm C8734                   # 取消收藏
py -m comphunter history                             # 最近 20 条查询日志（search/part/compare/params/datasheet/bom 自动记录）
py -m comphunter history --kind search,part --limit 50  # 只看检索/查价；--clear 清空
```

用途：用户说“上次买过的那个料”或“我常备的料涨价没”，先 `history` / `favorite list` 找 id，再 `favorite show` 或 `part` 拿实时价，不要凭记忆猜。

### Web UI

`py -m comphunter webui` 启动本地服务（默认 http://127.0.0.1:8765，自动开浏览器）。九个 Tab 对应 `search/part/compare/substitute/resolve/params/bom` + **收藏 ⭐ / 历史 🕘**，全部走同一引擎；浏览器里的检索/查价/比价/替代料/型号解析/参数/BOM 同样自动写查询历史。**替代料 Tab**：输入主料 C 号/型号 → 官方替代料清单 + 跨源比价 + 各数量最低价购买链接；**型号解析 Tab**：输入厂商型号 → 全部 C 号变体（封装/库存/最低价）。BOM Tab 支持**上传 .xlsx/.csv/.txt 文件**（或直接粘贴 Excel 复制内容），勾选"最优采购计划"即输出每行最低价供应商采购单；表格带"解析型号(自动补全)"列，含糊型号会高亮候选提示。收藏 Tab 可加料号（自动抓价格快照+备注）、一键并发刷新实时价、删除；历史 Tab 可过滤/清空。内部 JSON 接口 `/api/search /api/part /api/compare /api/substitute /api/resolve /api/params /api/bom /api/favorites /api/favorite/add /api/favorite/remove /api/favorites/prices /api/history /api/history/clear` 也可供脚本调用（`/api/bom` 支持 xlsx 二进制上传）。`--no-browser` 只起服务不开浏览器，`--port` 改端口。

## 数据源

| source | 数据 | 需要 |
| --- | --- | --- |
| `lceda` | 立创商城（szlcsc）CNY 阶梯价、库存、封装、数据手册、JLC 元件等级、搜索 | 无 |
| `lcsc` | LCSC.com USD 阶梯价、**结构化参数表**、替代料、生命周期 | 无（需 C 号）|
| `jlc` | 嘉立创 SMT 贴片库库存 + USD 价（Basic/Preferred/Extended）| 无（需 C 号）|
| `mouser` | USD 阶梯价、库存、参数 | 环境变量 `MOUSER_SEARCH_API_KEY` |
| `digikey` | USD 阶梯价、参数、状态 | `DIGIKEY_CLIENT_ID` + `DIGIKEY_CLIENT_SECRET` |

`part` 传型号时先用 lceda 精确匹配解析出 C 号，再按 C 号并行查 lceda/lcsc/jlc；配了 key 才追加 mouser/digikey。传 C 号则直接查三源。记录字段：
`source currency tax sku mpn brand package description category stock moq multiple pack_qty pack_unit price_breaks[{qty,price}] datasheet url params lifecycle jlc_class alternates note fetched_at`。
`null` 表示该源不提供。
`jlc` 为 tscircuit 社区镜像的嘉立创贴片库数据（**非官方**），仅供选型参考；价格/库存为抓取快照，下单以官网为准。

## 读数字

- `price_breaks[0].qty` 是最小可买数量（lceda 的阻容常从 100 起）。
- LCSC USD ≈ lceda CNY ÷ 6.07（多数料号）；偏差大说明两边价目不同，不是 bug。
- `jlc` 库存是**嘉立创 SMT 贴片仓**，与 LCSC 零售库存是两回事。
- lceda 是挂牌价；优惠券/会员价/运费不在内。
- 立创商城不含税原价 ≈ 含税价 ÷ 1.13。

## 故障处理

- `SchemaError`：上游接口改版。如实上报，不要用猜的数字硬凑。
- `check` 任一源失败会非零退出；结果可疑时先跑 `check`。
- 这些是非官方接口，仅供低频率交互使用；**不要循环抓取成千上万个料号**，注意限速与对方站点条款。
- MCP 方式：`py -m comphunter mcp`（stdio JSON-RPC）。检索/查价/BOM 类工具自动写日志；共 14 个工具：search_components / get_component / compare_prices / find_substitutes / resolve_variants / search_by_params / get_datasheet / check_sources / favorite_add / favorite_list / favorite_remove / favorite_prices / history / quote_bom。
