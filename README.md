# 🔍 comphunter —— 元器件检索与比价 Agent

面向硬件开发人员的元器件检索 Agent：你描述要什么（型号、封装、串口/内核等参数），它给出
**可直达的购买链接**（立创商城、立创国际、嘉立创等）和**跨商城价格比对**，还能按参数做选型筛选、下载数据手册。

> 三种形态，同一套引擎：
> 1. **CLI** —— 终端直接查（零安装，Python 3 标准库）
> 2. **MCP Server** —— 接入任意 MCP 客户端（Cursor、Claude Desktop 等），让 AI 直接帮你查
> 3. **Agent Skill** —— `SKILL.md`，教 Agent 怎么正确使用（不编价格、必给链接、标注币种）
> 4. **Web UI** —— `webui` 启动本地浏览器界面：检索/查询/比价/替代料/型号解析/参数/BOM 全可视化

---

## 功能一览

| 能力 | 说明 | 命令 |
| --- | --- | --- |
| 关键词/型号检索 | "stm32f103c8t6"、"LDO 3.3V SOT-23" | `search` |
| 多源价格/库存 | 立创中国(CNY)+立创国际(USD)+嘉立创(USD) 一次拉齐 | `part` |
| 采购量计价 | 按 MOQ/阶梯价算指定数量的单价与总价 | `part --qty` |
| 价格比对 | 同数量对齐、分币种给最低价 + 购买链接 | `compare` |
| 替代料比价 | 主料缺货/太贵 → 官方替代料清单 + 跨源比价，标出各数量最低价与购买链接 | `substitute` |
| 型号变体解析 | 同一型号的全部 C 号变体（不同包装/封装 + 同系列国产兼容料），各附封装/库存/最低价 | `resolve` |
| 参数选型 | "Cortex-M3、IO≥30、LQFP-48、3 个串口" 筛出候选 | `params` |
| 数据手册 | 自动解析并下载 PDF（支持直接传 URL） | `datasheet` |
| BOM 批量报价 | CSV/TSV/**Excel(.xlsx)** 文件、内联文本或 stdin 批量报价，C 号自动补全精确型号，按供应商汇总 | `bom` |
| BOM 最优采购计划 | 每行在首选币种内选总价最低供应商，生成采购清单与计划总价 | `bom --plan` |
| Web UI | 本地浏览器界面：检索/查询/比价/替代料/型号解析/参数/BOM(.xlsx 上传)/收藏/历史 九合一 | `webui` |
| 收藏常用料号 | 收藏并缓存价格快照+备注，`favorite show` 一键刷新实时价 | `favorite` |
| 查询历史 | 检索/查价自动记日志，可过滤复用上次条件 | `history` |
| 健康检查 | 每个数据源是否可用 | `check` |
| AI 接入 | 14 个 MCP 工具供任意 MCP 客户端调用 | `mcp` |

实拍样例（真实输出）：

```
$ py -m comphunter part C8734 --qty 1,1000
# C8734
[lceda] C8734 STM32F103C8T6  ST(意法半导体)  LQFP-48(7x7)
    库存=37334  币种=CNY incl. 13% VAT
    阶梯价: 1@8.85, 10@7.65, 30@6.8, 250@6.03, 500@5.67
    采购价: 1个=8.85CNY, 1000个=5.52CNY
    购买: https://item.szlcsc.com/9243.html
[lcsc] C8734 STM32F103C8T6  ST  LQFP-48(7x7)
    库存=37334  币种=USD excl.
    采购价: 1个=1.4543USD, 1000个=0.9071USD
    购买: https://www.lcsc.com/product-detail/C8734.html
[jlc]  C8734 STM32F103C8T6     LQFP-48(7x7)
    库存=214933 币种=USD excl.  (JLC 贴片仓)
    采购价: 1个=1.4407USD, 1000个=0.8986USD
    购买: https://jlcpcb.com/partdetail/C8734
```

```
$ py -m comphunter compare C8734 --qty 1,100,1000
源/SKU        型号             币种    1个    100个  1000个
lceda/C8734  STM32F103C8T6   CNY  8.85  6.80  5.52
lcsc/C8734   STM32F103C8T6   USD  1.45  1.12  0.91
jlc/C8734    STM32F103C8T6   USD  1.44  1.11  0.90
各币种最低价:
  1个: CNY lceda C8734 8.85 | USD jlc C8734 1.4407
      购买(lceda): https://item.szlcsc.com/9243.html
  100个: CNY lceda C8734 6.8 | USD jlc C8734 1.107
  1000个: CNY lceda C8734 5.52 | USD jlc C8734 0.8986
```

```
$ py -m comphunter params stm32f103 --require "CPU Core=Cortex-M3" "Number of I/O>=30" "封装=LQFP-48"
✓ [lcsc] C8734 STM32F103C8T6  ST  LQFP-48(7x7)  库存=37334 USD
    参数: ADC (Bit)=12bit; Number of I/O=37; ...; CPU Core=ARM Cortex-M3
    购买: https://www.lcsc.com/product-detail/C8734.html
未命中（参数不符）:
  - C19671 STM32F103T8U6
  - C8363  STM32F103TBU6
```

```
$ py -m comphunter substitute C8734 --qty 1,100 --force-cny   # 替代料 + 跨源比价
# 替代料 C8734（数量档: 1, 100）
  替代料 5 个: C2969777, C1121900, C1338636, C2687451, C556576
C号        型号               品牌         封装
C2687451  CH32F103C8T6     WCH(沁恒)    LQFP-48(7x7)
C556576   CKS32F103C8T6    CKS(中科芯)   LQFP-48(7x7)
...（跨源比价表略，见命令行实测）
各数量最低价（各币种）:
  1个: CNY lceda C2687451 7.25
      购买(lceda): https://item.szlcsc.com/2791510.html
  100个: CNY lceda C2687451 5.41
      购买(lceda): https://item.szlcsc.com/2791510.html
```

```
$ py -m comphunter resolve STM32F103C8T6 --qty 1    # 型号 -> 全部 C 号变体
# 型号解析 STM32F103C8T6（C 号变体 4 个）
C号        型号               品牌          封装            库存     各币种最低价
C8734     STM32F103C8T6    ST(意法半导体)   LQFP-48(7x7)  34318  8.85CNY 1.4407USD
C2969777  STM32F103C8T6TR  ST(意法半导体)   LQFP-48(7x7)  4      12.48CNY 2.0316USD
C393540   APM32F103C8T6    Geehy(极海半导  LQFP-48(7x7)  3926   7.33CNY 1.1933USD
C3151837  FCM32F103C8T6    FCM(闪芯微)    LQFP-48(7x7)  693    5.54CNY 0.9019USD
  购买 C8734: https://item.szlcsc.com/9243.html
  购买 C3151837: https://item.szlcsc.com/3713114.html
相关（同系列/国产兼容）:
  C22396880  LCKFB-DKX-STM32F103C8T6  (立创开发板)
```

```
$ py -m comphunter bom 我的清单.xlsx          # Excel 文件直接报价（.csv/.tsv/.txt 同样支持）
# BOM 报价（2 行料号，源: lceda, lcsc, jlc）
行  料号             数量   源      币种   单价     总额      库存
2  C8734          50   lceda  CNY  6.8    340.00  ✓
2  C8734          50   lcsc   USD  1.117  55.87   ✓
2  C8734          50   jlc    USD  1.107  55.35   ✓
3  STM32F103C8T6  100  lceda  CNY  6.8    680.00  ✓
3  STM32F103C8T6  100  lcsc   USD  1.117  111.74  ✓
3  STM32F103C8T6  100  jlc    USD  1.107  110.70  ✓

型号补全 / 提示：
  第 2 行 C8734 -> STM32F103C8T6  (ST(意法半导体), LQFP-48(7x7))

各供应商汇总（每行取该币种最低价的供应商）：
  lceda  CNY   2 行, 150 pcs, 合计 1020.00 CNY
       直达: https://item.szlcsc.com/9243.html
  jlc    USD   2 行, 150 pcs, 合计 166.05 USD
       直达: https://jlcpcb.com/partdetail/C8734
```

```
$ py -m comphunter bom "u-blox NEO-M8N,5"     # 含糊型号 -> 列出候选，提示改用 C 号
# BOM 报价（1 行料号，源: lceda, lcsc, jlc）
行  料号              数量  源  币种  单价  总额  库存
1  u-blox NEO-M8N  5   -  -   -   -   无结果

型号补全 / 提示：
  ⚠ 第 1 行 u-blox NEO-M8N 未精确匹配，候选：
      C6330769  NEO-M8N-0  (U-BLOX(优北罗))
    提示：改用 C 号（如 C6330769）或完整型号+封装可精确报价。
```

```
$ py -m comphunter bom "STM32F103C8T6,100`nAMS1117-3.3,50`nC8734,10`nC2687451,30" --plan
# 最优采购计划（首选币种 CNY，每行一个最低价供应商）
  行  料号             数量   采购源    币种   单价      总额      库存  链接
  1  STM32F103C8T6  100  lceda  CNY  6.8     680.00  ✓   https://item.szlcsc.com/9243.html
  2  AMS1117-3.3    50   lceda  CNY  0.2418  12.09   ✓   https://item.szlcsc.com/22043131.html
  3  C8734          10   lceda  CNY  7.65    76.50   ✓   https://item.szlcsc.com/9243.html
  4  C2687451       30   lceda  CNY  5.41    162.30  ✓   https://item.szlcsc.com/2791510.html
  计划合计: 930.89 CNY  （混合币种时仅按首选币种汇总）
  按供应商:
    lceda  CNY  4 行, 190 pcs, 合计 930.89 CNY
          直达: https://item.szlcsc.com/9243.html
```

---

## 快速开始

> 🖱️ **Windows 一键体验**：克隆后在文件夹里**双击 `webui.bat`**，浏览器自动打开 `http://127.0.0.1:8765/`；改端口用 `webui.bat 9000`。
>
> 也可命令行：[`webui.bat`](webui.bat) 已在仓库根目录，自动检测 Python、UTF-8 显示。

**环境要求**：Windows 自带的 `py`（Python 3 启动器）即可，**零第三方依赖**（只用标准库 urllib / threading / argparse）。

```powershell
git clone https://github.com/theworldk/comphunter.git
cd comphunter

# 健康检查（确认 3 个免 key 数据源都在线）
py -m comphunter check

# 检索
py -m comphunter search stm32f103c8t6
py -m comphunter search "LDO 3.3V SOT-23" --limit 10

# 查价格/库存 + 指定采购量
py -m comphunter part C8734 --qty 1,100,1000
py -m comphunter part stm32f103c8t6 --qty 10,500
py -m comphunter part C8734 C8323 C8322 --qty 100        # 多料号（BOM）

# 价格比对
py -m comphunter compare C8734 --qty 1,100,1000
py -m comphunter compare C8734 --qty 100 --force-cny     # USD 按汇率折 CNY 估算

# 替代料比价（主料缺货/太贵时找可替换件，含跨源比价与购买链接）
py -m comphunter substitute C8734 --qty 1,100,1000
py -m comphunter substitute C8734 --force-cny            # USD 折算 CNY 同表对比

# 型号变体解析（同一型号的全部 C 号变体：不同包装/封装 + 国产兼容料）
py -m comphunter resolve STM32F103C8T6 --qty 1,100

# 参数选型（支持中文参数名）
py -m comphunter params stm32f103 --require "CPU Core=Cortex-M3" "Number of I/O>=30" "封装=LQFP-48"
py -m comphunter params stm32f103 --require "内核=Cortex-M3" "IO口数量>=30" "封装=LQFP-48"

# 数据手册
py -m comphunter datasheet C8734 -o datasheets
py -m comphunter datasheet "https://.../xxx.pdf" -o datasheets

# BOM 批量报价（文件 / 内联文本 / stdin；.csv/.tsv/.xlsx/.txt 均可，C 号自动补全精确型号）
py -m comphunter bom boms/我的清单.csv
py -m comphunter bom boms/我的清单.xlsx
py -m comphunter bom "STM32F103C8T6,100`nAMS1117-3.3,20"
py -m comphunter bom "STM32F103C8T6,100`nAMS1117-3.3,50" --plan   # 最优采购计划（每行选最低价供应商）
Get-Content boms\清单.csv | py -m comphunter bom -
py -m comphunter bom boms\清单.xlsx --json

# Web UI（浏览器界面：检索/查询/比价/替代料/型号解析/参数/BOM(.xlsx 上传)/收藏/历史）
webui.bat                        # Windows 一键：双击启动，浏览器自动打开
py -m comphunter webui                # 自动打开浏览器 http://127.0.0.1:8765
py -m comphunter webui --port 9000 --no-browser

# 收藏常用料号（自动抓价格快照 + 备注），下次购买快速查价
py -m comphunter favorite add C8734 --note 主力MCU
py -m comphunter favorite show --qty 1,100,1000   # 并发刷新全部收藏实时价
py -m comphunter favorite list

# 查询历史（检索/查价自动记录，方便复用上次条件）
py -m comphunter history --limit 20
py -m comphunter history --kind search,part

# JSON 输出（供脚本/管道使用，所有子命令均支持）
py -m comphunter part C8734 --json
```

Windows 也可以把 `bin` 加入 PATH 后直接用 `comphunter` / `comphunter-mcp`。

### MCP 接入（让任意 MCP 客户端直接调用）

服务端是 stdio 上的 JSON-RPC（Content-Length 帧），零依赖：

```bash
py -m comphunter mcp          # 等价于 py -m comphunter.mcp_server
```

在任意支持 MCP 的客户端中注册一个 stdio server，`command` 填 `py`、`args` 填
`["-m", "comphunter", "mcp"]`、`cwd` 指向你 clone 下来的仓库目录。例如 Cursor：
Settings → MCP → Add server，类型选 `command`，命令同上。典型的 `.mcp.json`：

```json
{
  "mcpServers": {
    "comphunter": {
      "command": "py",
      "args": ["-m", "comphunter", "mcp"],
      "cwd": "C:\\path\\to\\comphunter"   # 改为你 clone 下来的仓库路径
    }
  }
}
```

暴露的 14 个工具（检索/查价/BOM 类工具会自动记录到查询历史）：

| 工具 | 作用 |
| --- | --- |
| `search_components` | 关键词/型号检索（默认立创中国）|
| `get_component` | C 号/型号跨源查价格/库存/参数/替代料 |
| `compare_prices` | 多商城比价（可 force_cny 折算）|
| `find_substitutes` | 替代料 + 比价：主料 → 官方替代料清单 + 跨源比价，标出各数量最低价与直达购买链接 |
| `resolve_variants` | 型号解析：展开同一型号的全部 C 号变体（包装/封装/国产兼容料），附封装/库存/最低价/购买链接 |
| `search_by_params` | 按结构化参数筛选选型 |
| `get_datasheet` | 下载数据手册 PDF |
| `check_sources` | 各数据源健康检查 |
| `favorite_add` | 收藏元器件（C 号或型号），自动抓价格/库存/购买链接快照 + 备注 |
| `favorite_list` | 列出全部收藏（含快照与购买链接）|
| `favorite_remove` | 取消收藏 |
| `favorite_prices` | 刷新收藏的实时价格/库存（可指定 ids、qty 档位）|
| `history` | 查询历史日志（按 kind 过滤）+ 按类型统计 |
| `quote_bom` | 整张 BOM 清单批量报价（粘贴 CSV/TSV，每行 料号,数量,位号），逐行多源比价 + 供应商汇总，C 号自动补全精确型号；`plan=true` 额外返回最优采购计划（每行选最低价供应商） |

协议健康检查：`py -m comphunter.mcp_server --check`。

### 安装成 Skill（让 AI 直接会用）

本项目是标准的 Codex/Claude Skill（`SKILL.md` 在仓库根目录）。两种安装方式：

**方式 A：官方安装器（推荐，一条命令）**

```bash
python scripts/install-skill-from-github.py --repo theworldk/comphunter --path .
# 或指定分支
python scripts/install-skill-from-github.py --repo theworldk/comphunter --path . --ref main
```

**方式 B：手动 clone 到技能目录**

```bash
git clone https://github.com/theworldk/comphunter.git "$HOME/.codex/skills/comphunter"
# Windows PowerShell：
# git clone https://github.com/theworldk/comphunter.git "$env:USERPROFILE\.codex\skills\comphunter"
```

安装后，AI 读到 `SKILL.md` 就知道：查元器件必须运行真实命令、价格必须带币种口径、必须给可直达的购买链接——不会编造价格。装完在下一轮对话生效。

> 想先试用再安装：`git clone` 后直接 `py -m comphunter search stm32f103c8t6` 即可，零依赖。

---

## 数据源说明

### 免 key（开箱即用）

| source | 数据内容 | 币种/含税 |
| --- | --- | --- |
| `lceda`（立创商城 szlcsc）| CNY 阶梯价、库存、封装、数据手册、JLC 元件等级、关键词搜索 | CNY 含 13% VAT |
| `lcsc`（立创国际 LCSC.com）| USD 阶梯价、**结构化参数表**、替代料、生命周期 | USD 不含税 |
| `jlc`（嘉立创 SMT 贴片库）| 贴片仓库存、USD 价格、Basic/Preferred/Extended | USD 不含税 |

> 说明：lceda 为立创商城接口（`https://pro.lceda.cn/api/eda/product/search`、`item.szlcsc.com` 购买页），lcsc 为 `wmsc.lcsc.com` 国际站详情接口，jlc 为 `jlcsearch.tscircuit.com` 组装库接口。

### 需 API key（可选，配了才启用）

| source | 需要 | 申请 |
| --- | --- | --- |
| `mouser` | `MOUSER_SEARCH_API_KEY` | https://www.mouser.com/ |
| `digikey` | `DIGIKEY_CLIENT_ID` + `DIGIKEY_CLIENT_SECRET` | https://developer.digikey.com/ |

```powershell
$env:MOUSER_SEARCH_API_KEY="..."
$env:DIGIKEY_CLIENT_ID="..."
$env:DIGIKEY_CLIENT_SECRET="..."
py -m comphunter part STM32F103C8T6 --sources lceda,lcsc,jlc,mouser,digikey
```

未配置时对应源会如实报告 `NotConfigured`，**绝不编数据**。

### 合规免责声明

- 上述中国商城接口为**非官方/未公开文档接口**，仅供低频率、个人/学习/研究用途的交互式查询；
  请勿高频抓取、勿用于商业爬虫；使用时遵守各站点服务条款与 `robots.txt`，接口变更请以官方为准。
- 本工具仅以普通浏览器身份读取公开数据，不绕过任何登录/验证码/反爬鉴权，不破解接口、不留后门。
- `jlc` 数据来自 **tscircuit 社区镜像**（`jlcsearch.tscircuit.com`），非嘉立创官方接口，仅供选型参考；
  `mouser` / `digikey` 为官方 API（需自行申请 key，见上表）。
- 价格/库存为抓取时刻快照（每条记录含 `fetched_at`），下单前请以商城页面为准。
- 本项目与立创商城/嘉立创/LCSC/Mouser/DigiKey/tscircuit 等均无隶属或背书关系；
  所有价格/库存/描述等数据版权归各商城所有，本仓库仅转发展示。
- README 中出现的 STM32、立创商城、嘉立创、LCSC、JLCPCB、Mouser、DigiKey、tscircuit 等
  商标与名称归各自所有者所有，仅作检索与来源标识的描述性使用。
- 本项目代码以 [MIT License](LICENSE) 开源，许可范围仅限本仓库代码，不含任何第三方数据。
- 违反上述限制导致的任何纠纷与损失，由使用者自行承担。---

## 架构

```
┌─ 用户提问 ─────────────────────────────────────────────┐
│  "我要 STM32F103C8T6" / "Cortex-M3, IO≥30, LQFP-48"    │
└──────────────────────┬─────────────────────────────────┘
                       ▼
        ┌──────────────────────────────┐
        │  comphunter 引擎（Python 标准库，零依赖）        │
        │  cli.py       命令行入口 + 人类可读表格/JSON      │
        │  mcp_server.py MCP stdio 服务器（14 个工具）      │
        │  store.py     查询历史 + 收藏（~/.comphunter）     │
        │  webui.py     浏览器界面（stdlib HTTP + 14 个 API） │
        │  search.py    多源并发检索 + 参数筛选（中文别名）   │
        │  compare.py   同数量对齐 + 分币种最低价比对        │
        │  bom.py       BOM 解析(CSV/TSV/xlsx/GBK) + C 号补全  │
        │  sources/     统一适配层 record/breaks/at_qty     │
        └───┬────────┬────────┬────────┬────────┬─────────┘
            ▼        ▼        ▼        ▼        ▼
        lceda     lcsc      jlc    mouser*   digikey*
        (CNY)    (USD)    (USD)    (USD)     (USD)
        免 key    免 key   免 key   需 key    需 key
   (* 配置 key 后自动启用；统一 60s TTL 缓存 + 并发)
```

项目结构：

```
outputs/comphunter/
├── README.md                 # 本文档
├── SKILL.md                  # Agent Skill（教 AI 怎么正确用）
├── bin/                      # Windows 启动脚本（comphunter / comphunter-mcp）
├── comphunter/               # Python 包
│   ├── __init__.py  __main__.py
│   ├── cli.py  search.py  compare.py  bom.py  store.py
│   ├── mcp_server.py  webui.py
│   └── sources/  common.py lceda.py lcsc.py jlc.py mouser.py digikey.py
└── datasheets/               # datasheet 命令的下载输出
```

---

## 路线图（Roadmap）

- [x] **v0.1 MVP**：三源免 key 检索/价格/库存/参数筛选/比价/数据手册 + CLI + MCP + Skill
- [ ] 官方 API 适配：立创商城开放平台、Mouser/DigiKey 完整配 key 流程（已留接口）
- [x] BOM 批量：CSV/TSV/Excel(xlsx) 文件批量报价 + C 号自动补全精确型号 + 供应商汇总（`bom`）
- [x] 收藏与查询历史：常用料号收藏、一键刷新实时价、检索日志复用（`favorite` / `history`，数据存 `~/.comphunter`）
- [x] 替代料比价 + 型号变体解析：吸收 lcsc-cli-unofficial 的 substitute/resolve 思路，`substitute` / `resolve` 命令 + MCP 工具 + Web UI
- [x] BOM 最优采购计划：吸收 bom_checker 的最优采购单分配，`bom --plan` 每行选最低价供应商，生成采购清单与计划总价
- [ ] 汇率实时获取（当前 TTL 缓存，汇率默认 7.2 可配 `COMPHUNTER_USD_CNY`）
- [x] Web UI：图形化选型与比价（`webui`）
- [ ] 价格历史曲线：跟踪涨跌，缺货预警
- [ ] 更多中国商城：华秋商城、得捷中国、贸泽中国

---

## 关联文档

- 调研报告：[docs/元器件检索Agent-GitHub优秀案例调研报告.md](docs/元器件检索Agent-GitHub优秀案例调研报告.md)（「先上 GitHub 学习优秀案例」阶段成果）
- 案例清单：[docs/元器件检索项目清单.csv](docs/元器件检索项目清单.csv)
- License：[LICENSE](LICENSE)（MIT，含数据/商标合规声明）｜ 安全策略：[SECURITY.md](SECURITY.md)
