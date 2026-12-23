# 元器件检索 Agent —— GitHub 优秀案例调研报告

> 面向硬件开发人员：输入元器件需求（型号/封装/特殊串口/芯片等）→ 返回可直达的购买链接（如立创商城 LCSC 的 STM32F103C8T6）→ 支持多供应商价格比对。
> 本报告是「先上 GitHub 学习优秀案例」阶段的研究成果，调研时间：2026-12-23，通过 GitHub 仓库搜索 + README 深度阅读完成。

---

## 一、核心结论（TL;DR）

1. **你要做的事，GitHub 上已经有人做了 80%。** 从「多供应商聚合比价」「立创/嘉立创生态」「AI Agent / MCP 形态」三个方向都有可直接参考甚至直接改造的开源项目。
2. **数据获取有三条主流路线**，应组合使用而非二选一：
   - 官方 API：DigiKey / Mouser / TME / element14 都有免费开发者账号（量大、稳定、合规）；
   - 非官方接口：立创 LCSC（经 JLCEDA/LCSearch）与 JLCPCB 有被社区广泛使用的公开接口（免 key，覆盖 150 万+ 料，但属灰色地带、有 ToS 风险）；
   - 浏览器爬虫：Playwright/curl_cffi 爬供应商站点，用作兜底（注意反爬与合规）。
3. **最值得直接借鉴的 4 个项目**：
   - `ArtrixTech/elec-price-hunter` —— 和你需求**几乎完全一致**的 Agent skill（LCSC 中国/国际 + JLCPCB + Mouser + DigiKey，中/美元阶梯价、库存、参数、datasheet）；
   - `MarvinTechLab/IntelligentElectronicComponentSearch` —— 多市场比价 + 自动生成**最优采购单（优化 BOM）**；
   - `eez-open/bom_checker` —— 专业级 BOM 比价器（Arrow/DigiKey/Farnell/LCSC/Mouser/TME，自动选最优价供应商），并且**把供应商 ToS 合规做进了设计**；
   - `Bouni/kicad-jlcpcb-tools`（2206★）+ `Cao21550/BOM1`（中文，立创+华秋双源）—— LCSC 料号体系与中文商城查询的最佳工程参考。
4. **形态趋势**：2026 年大量新项目都做成 **MCP Server / Agent Skill**（fbetter-components-mcp、tme-mcp、mouser-search-mcp、copper-kicad-mcp、easyeda-copilot 等），即「让 AI 编程助手/聊天机器人能直接调用元器件检索工具」。你的 Agent 做成 Skill / MCP 是最符合当前生态的方向。
5. **价格比对的关键难点不是“查”，而是“对”**：多商城同一型号的**归一化（MPN 清洗、料号映射、货币换算、阶梯价对齐）**才是核心价值，参考部分项目的做法。

---

## 二、项目全景（按方向分类）

### A. 多供应商聚合搜索 + 价格比对（最贴近你的需求）

| 项目 | 星数 | 语言 | 定位 | 链接 |
|---|---|---|---|---|
| IntelligentElectronicComponentSearch | 9 | Python | 多市场(DigiKey/Mouser/TME/element14)实时比价，生成最优采购单 xlsx | github.com/MarvinTechLab/IntelligentElectronicComponentSearch |
| PartScout | 6 | C#/.NET+React | Docker Web 应用，一次搜多家供应商，比库存/价格/阶梯价/MOQ/生命周期/datasheet | github.com/devzwf/partscout |
| EEZ BOM checker | 5 | TypeScript/Electron | 专业 BOM 比价器：Arrow/DigiKey/Farnell/LCSC/Mouser/TME，自动选最优价供应商，ToS 合规设计 | github.com/eez-open/bom_checker |
| PartFuse | 4 | Python/多语言 | 统一比价 API（Mouser/DigiKey/TME），部署于 RapidAPI | github.com/PartFuse/partfuse-examples |
| bom-parts-sourcing | 0 | TypeScript/Next.js | 服务端多供应商搜索接口：JLCPCB（JLCSearch 免 key，150 万+料）+ DigiKey OAuth + Mouser | github.com/andrespineda/bom-parts-sourcing |
| GetComponentPrices | 2 | C# | 调用 Farnell/TME/Mouser/DigiKey 四家 API 取价 | github.com/britofilipe7/GetComponentPrices |
| AI-Powered-Agentic-Electronics-Procurement | 0 | Jupyter/Python | 多智能体：电路搜索→器件提取→核验→BOM 生成→供应商价格可用性比对 | github.com/Laxmi0403/AI-Powered-Agentic-Electronics-Procurement |

### B. 立创 / 嘉立创（LCSC、JLCPCB、EasyEDA）生态 —— 中文元器件数据源的重点参考

| 项目 | 星数 | 语言 | 定位 | 链接 |
|---|---|---|---|---|
| kicad-jlcpcb-tools | 2206 | Python/KiCad | KiCad 插件：查询 JLCPCB 部件库、分配 LCSC 料号、生成 BOM/CPL | github.com/Bouni/kicad-jlcpcb-tools |
| easyeda2kicad.py | 1820 | Python | 把任意 LCSC 元件（含 EasyEDA）转成 KiCad 库 | github.com/uPesy/easyeda2kicad.py |
| Fabrication-Toolkit | 723 | Python | JLC PCB 制造插件（KiCad） | github.com/bennymeg/Fabrication-Toolkit |
| easyeda-copilot | 241 | TypeScript | AI 助手：自然语言生成原理图、**浏览 LCSC 目录比对选件** | github.com/biosshot/easyeda-copilot |
| seex / npnp | 196 / 77 | Rust | 批量把立创元件导出为 AD/KiCad/Cadence 库 | github.com/kurveno/seex、github.com/kurveno/npnp |
| LCSC3D | 178 | Python | 按 C 编号批量下载 3D 模型、导出 AD 库 | github.com/Travelerrrrrr/LCSC3D |
| lceda_step_downloader | 164 | C# | 搜索 LCSC 元件并批量下载 STEP 3D 模型 | github.com/seishinkouki/lceda_step_downloader |
| jlc-kicad-lib-loader | 114 | Python | 浏览/下载 JLCPCB/LCSC 元件进 KiCad | github.com/dsa-t/jlc-kicad-lib-loader |
| kicad-lcsc-manager | 88 | Python | KiCad 插件：导入 LCSC/EasyEDA 符号封装 3D | github.com/hulryung/kicad-lcsc-manager |
| altium_jlcpcb_libraries | 73 | 数据 | 从 **web API 自动生成** JLCPCB 部件 Altium 库 | github.com/gsuberland/altium_jlcpcb_libraries |
| getparts | 53 | Python | 扫码枪读供应商条形码（DigiKey/Mouser/LCSC）查料 | github.com/maholli/getparts |
| **BOM1**（中文） | 2 | Python/PySide6 | 本地桌面工具：**批量查立创+华秋库存价格回填 BOM**，curl_cffi 反爬、SQLite 缓存、阶梯价 | github.com/Cao21550/BOM1 |
| **lcsc-cli-unofficial**（中文） | 0 | Go | 立创命令行：搜料/详情/替代比价/datasheet/EasyEDA 导出/BOM，**自带 agent skill 包** | github.com/Evsdrg/lcsc-cli-unofficial |

### C. 元器件数据库 / 库存管理系统（数据模型、供应商集成的参考）

| 项目 | 星数 | 语言 | 定位 | 链接 |
|---|---|---|---|---|
| InvenTree | 8245 | Python/Django | 开源库存管理系统，含供应商/价格/BOM/采购 | github.com/inventree/InvenTree |
| Part-DB | 1894 | PHP/Symfony | 元器件库存管理；支持 Octopart/DigiKey/Farnell/LCSC/TME 自动取数、**AI 提取 datasheet、内置 MCP Server** | github.com/Part-DB/Part-DB-server |
| Binner | 549 | C#/.NET | 个人部件库存：自动查 DigiKey/Mouser/Arrow/Octopart(Nexar)/TME | github.com/replaysMike/Binner |
| Ki-nTree | 253 | Python | KiCad + InvenTree + DigiKey 自动化建库 | github.com/sparkmicro/Ki-nTree |
| inventree-part-import | 91 | Python | 从 DigiKey/LCSC/Mouser 等导入部件到 InvenTree | github.com/30350n/inventree-part-import |

### D. AI Agent / MCP / Skill 形态（2026 趋势，最贴合“Agent”定位）

| 项目 | 星数 | 语言 | 定位 | 链接 |
|---|---|---|---|---|
| **elec-price-hunter** | 3 | Python | **Agent skill**：LCSC(中国/国际)+JLCPCB+Mouser+DigiKey，中/美元价、库存、参数、datasheet | github.com/ArtrixTech/elec-price-hunter |
| fbetter-components-mcp | 1 | Python/Node | MCP：搜索/详情/对比/替代料/可用性/BOM 分析/询价（10 个工具） | github.com/Jucani/fbetter-components-mcp |
| tme-mcp | 1 | Python/FastMCP | TME 13 个工具：搜索/价格/库存/datasheet/URL 生成 | github.com/simon-77/tme-mcp |
| mouser-search-mcp | 5 | Python | Mouser 搜索 API 的 MCP Server | github.com/cmaurer/mouser-search-mcp |
| siliconexpert-mcp-server | 1 | Python | SiliconExpert Direct API 的 MCP（47 工具，生命周期/交叉参考/合规） | github.com/petervalencic/siliconexpert-mcp-server |
| copper-kicad-mcp | 154 | Python | MCP：让 AI 设计可下单 KiCad 板（含 LCSC 选料） | github.com/claynicholson/copper-kicad-mcp |
| heypcb-mcp | 126 | TypeScript | MCP：给 AI 一个 PCB 工程师 | github.com/HeyPCB/heypcb-mcp |
| easyeda-mcp-pro | 100 | TypeScript | EasyEDA Pro MCP：原理图/PCB/DRC/**BOM sourcing** | github.com/oaslananka/easyeda-mcp-pro |
| AI-BOM-Quote | 0 | Python | AI 报价：解析 BOM→AI 标准化型号→Mouser/DigiKey 实时数据→汇总报价（含替代料） | github.com/happydragon111/AI-BOM-Quote |

### E. 单供应商 API 封装 / 爬虫（接入细节参考）

| 项目 | 星数 | 定位 | 链接 |
|---|---|---|---|
| mouser-api | 41 | Mouser 官方 Search API 的 Python 封装 | github.com/sparkmicro/mouser-api |
| digikey-scraper | 1 | DigiKey 的 REST 爬虫 API（30+ 字段、阶梯价、100 次/月免费） | github.com/omkarcloud/digikey-scraper |
| AgenticScraper | 1 | **Agentic 爬虫方案文档**：MPN 搜索/参数搜索/交叉引用三种模式 + LLM 决策 | github.com/nirbaram/AgenticScraper |
| octopart（家族） | 150/39/36/34 | Octopart/Nexar 聚合 API 及各类客户端（含 KiCad BOM、摄像头识别 nazar） | github.com/m3dev/octoparts 等 |
| PartsView | 6 | 按文字/图片/语音搜元件（Octopart） | github.com/parezj/PartsView |

---

## 三、重点案例深度拆解（可直接“抄作业”的部分）

### 案例 1：elec-price-hunter（Agent skill，最接近你的目标）
- **做什么**：`eph.py part C8734 --qty 10,100,1000`、`search "10k 0402"`、`datasheet STM32F103C8T6`、`check`。一个命令拿到中/美元**阶梯价、库存、参数、datasheet**。
- **数据源**：LCSC 中国（立创商城，**经 JLCEDA 接口**）+ LCSC 国际；JLCPCB、Mouser、DigiKey 也查。Mouser/DigiKey 逻辑改编自 kicad-happy（MIT）。
- **可借鉴点**：
  - 直接按“**数量阶梯**”组织价格（10/100/1000），正是硬件采购的报价习惯；
  - 明确标注「LCSC 中国接口为非官方、供低量交互使用」——**合规免责做法**；
  - 做成 `skills/` 目录结构（SKILL.md + scripts），可被 Claude/Codex 等 agent 直接加载。

### 案例 2：IntelligentElectronicComponentSearch（比价 + 最优采购单）
- **做什么**：GUI 程序，配置多市场 API key（DigiKey/Mouser/TME/element14）→ 输入器件与每板用量 → 一次搜完实时库存与价格 → **给出“每个商城买什么最划算”的推荐清单**并导出 xlsx。
- **可借鉴点**：把“比价”做成**最小化总成本的采购分配问题**，而不是简单的价格列表——这是面向真实采购的价值点。

### 案例 3：EEZ BOM checker（工程级 BOM 比价器）
- **做什么**：桌面应用，对 BOM 依次查 Arrow/DigiKey/Farnell/LCSC/Mouser/TME，报告库存、价格、MOQ、生命周期、RoHS，**逐个器件自动选最优价供应商**，支持更便宜阶梯价提示、最贵 TOP10 图表。
- **可借鉴点**：
  - **把供应商 ToS 合规做进软件设计**（导出带警告/密码保护、限制爬取频率）——大厂级细节；
  - 供应商接入做成可插拔（用 fake supplier 做 e2e 测试，不必碰真 API）；
  - 凭据用加密 vault 存储。

### 案例 4：bom-parts-sourcing（免 key 立创数据源的典范）
- **做什么**：Next.js 服务端接口，一次搜 JLCPCB + DigiKey + Mouser。**JLCPCB 用免费 JLCSearch API，免 key、150 万+ 器件**；DigiKey 用 OAuth2 + token 缓存；Mouser 用 API key。
- **返回格式示例**（这正是你想要的“链接直达”）：
  ```json
  { "supplier":"JLCPCB", "partNumber":"RC0402FR-07100KL", "manufacturer":"YAGEO",
    "footprint":"0402", "stock":2068667, "price":0.001, "currency":"USD",
    "url":"https://jlcpcb.com/partdetail/C60491", "lcscPart":"C60491" }
  ```
- **可借鉴点**：service-side 代理解决 CORS；**统一响应 schema**（supplier/partNumber/stock/price/currency/url/lcscPart）——这就是你要的“标准返回结构”模板。

### 案例 5：BOM1（中文商城查询 + 反爬实战）
- **做什么**：PySide6 桌面工具，批量查**立创商城 + 华秋商城**库存/价格/规格回填 BOM。
- **技术要点（非常有价值）**：
  - `curl_cffi` 模拟浏览器指纹规避 Akamai 反爬；HTTP/1.1 长连接；
  - `asyncio` 并发 + 限速器；稳定优先/速度优先两档；
  - SQLite 缓存（默认 7 天）使重复查询毫秒级；
  - 适配器模式：`BaseAdapter` → `LcscAdapter/HqchipAdapter/MockAdapter` + 注册工厂——**扩展新供应商的标准套路**。

### 案例 6：lcsc-cli-unofficial（立创命令行 + agent skill）
- **做什么**：Go 单二进制，`search / part / resolve(型号→全部C号) / filter / substitute(替代料比价) / pdf / eda / bom / catalogs`，`--json` 输出；自带 `skills/lcsc-parts/` agent skill 包。
- **可借鉴点**：`resolve`（型号→多品牌/封装/包装的多个 C 号）与 `substitute --price`（替代料 + 比价）把“替代料”这个硬件工程师高频需求做得很顺；`--json` 结构化输出对 agent 友好。

### 案例 7：PartFuse（统一比价 API 的商业化样本）
- **做什么**：一个 API 同时拿 Mouser/DigiKey/TME 的价格库存：`/api/v1/compare/{part_number}?qty=`、`/api/v1/bom/compare` 批量。
- **可借鉴点**：接口设计（单件 compare + 批量 BOM compare）、**数据 15–60 分钟缓存**、各供应商失败时返回 `supplier_unavailable/timeout` 部分结果而不是整单失败、统一按 offer 的 `currency` 字段处理多币种。

### 案例 8：Part-DB（数据模型 + AI 提取 + MCP 的综合范本）
- **做什么**：元器件库存系统；从云供应商（Octopart/DigiKey/Farnell/LCSC/TME）**自动取 datasheet 与价格**；**上传 PDF datasheet 用 AI 抽取参数建料**；浏览器插件从任意商城提交料；**自带 MCP Server 让 AI 访问库存**。
- **可借鉴点**：完整的数据模型（类别/封装/厂商/多库位/多币种价格/标签/BOM/项目）；“AI 读 PDF datasheet 抽参数”这条能力链和你的“特殊串口/芯片参数检索”需求强相关。

---

## 四、关键技术方案总结

### 4.1 数据源获取三路线（建议全部纳入架构）
| 路线 | 供应商 | 认证 | 优/缺点 |
|---|---|---|---|
| 官方 API | DigiKey(OAuth2)、Mouser(API Key)、TME(HMAC-SHA1)、element14 | 各注册免费开发者账号 | 稳定合规，但刻板、限流、部分需商户资质 |
| 非官方接口 | **LCSC 立创（JLCEDA/LCSearch）、JLCPCB（JLCSearch，免 key）**、华秋 | 无需 key 或登录态 | 免 key、料全（150 万+）、中文好；**灰色地带，ToS 风险**，可能随时变 |
| 浏览器爬虫 | 各站兜底 | 无 | 覆盖面全，但反爬（Akamai 等）与合规成本高 |

### 4.2 统一数据模型（agent 与前端共用的关键）
参考 bom-parts-sourcing / PartFuse 的 schema，每个结果应包含：
```
supplier, partNumber(商城料号如 C8734), mpn(厂商型号), manufacturer,
description, category, package/footprint, stock, currency,
price_tiers[{qty, price}], moq, lifecycle, rohs,
datasheet_url, buy_url(购买直达链接), lcscPart(若为立创)
```

### 4.3 比价引擎要点
- 先做 **MPN/料号归一化**（清洗、大小写、前后缀、多 C 号映射）；
- 按**数量阶梯对齐**（同一采购量比单价才有意义）；
- 统一**货币**（LCSC 人民币 vs Mouser/DigiKey 美元，参考汇率换算）；
- 结果按**含税/到手价**提示，避免误导；
- 提供 `替代料`（substitute/xref）检索：型号→等价料→再比价。

### 4.4 Agent 形态建议
- **MCP Server / Skill** 是 2026 社区主流（fbetter、tme、mouser、copper-kicad、easyeda-copilot 全是）。做成 MCP 后，Claude Code/Codex/Cursor 都能直接调用；
- 工具集合建议（参考 fbetter-components-mcp 的 10 工具）：`search_components` / `get_component_details` / `get_component_datasheet` / `compare_components` / `find_alternatives` / `check_availability` / `analyze_bom` / `source_bom` / `optimize_bom` / `request_quote`；
- 输出里**永远带上购买直达链接**（`buy_url`），这是面向硬件开发者的核心 KPI。

### 4.5 稳定性与合规
- 缓存（PartFuse 15–60 分钟、BOM1 7 天 SQLite）明显降低对上游的冲击；
- 限速 + 重试 + 部分结果降级（`supplier_unavailable`）；
- 明确标注“非官方接口”并对供应商 ToS 做分级处理（EEZ BOM checker 的做法）。

---

## 五、落地路线建议（基于以上调研）

**MVP（1 周内可跑通）**
1. 接入 **JLCPCB JLCSearch（免 key）** + **立创 LCSC（JLCEDA 非官方接口）**，实现「型号/关键词 → 结构化结果 + 购买链接」；
2. 实现 `search / part / compare / datasheet` 四个命令；
3. 先做成 **CLI + Skill 包**（参考 elec-price-hunter / lcsc-cli），再包一层 **MCP Server**。

**V1.5（补全比价）**
4. 接入 Mouser + DigiKey 官方 API（免费额度够用）；
5. 实现统一 schema、阶梯价对齐、汇率转换、`substitute` 替代料；
6. SQLite 缓存 + 限速 + 降级策略。

**V2.0（产品化）**
7. Web UI（参考 PartScout）；BOM 批量计价（参考 bom_checker / PartFuse）；
8. datasheet 上传 AI 抽参（参考 Part-DB）；与 KiCad/EasyEDA 打通（参考 kicad-jlcpcb-tools / easyeda-copilot）；
9. 考虑 Nexar(Octopart) API 做全球全量交叉引用（付费）。

---

## 六、风险与合规提醒

- **非官方接口（LCSC/JLCPCB）**：多个项目都明确声明“undocumented / 仅供低量交互 / 数据归商城所有”，长期依赖有失效与法律风险；大规模使用前应评估与嘉立创/立创的合作或商业接口。
- **爬虫反爬**：AKAMAI 等防护（BOM1 用 curl_cffi 模拟指纹）一旦过频会被封；务必限速。
- **各供应商 API ToS**：数据再分发、导出、缓存时长均有限制，参考 EEZ BOM checker 的合规设计（导出带警告/密码）。
- **价格时效性**：所有比价数据都要标注“抓取时间”，缓存要有过期与手动刷新。

---

## 附：调研数据源说明
- 本报告基于 GitHub 搜索（关键词：electronic component search / LCSC / octopart / price comparison / BOM / digikey / mouser / 立创商城 / 元器件查询 / LLM hardware agent 等）+ 逐项目 README 深读。
- 星数为调研当日数值，仅供排序参考。
- 详细项目清单另见 `元器件检索项目清单.csv`。
