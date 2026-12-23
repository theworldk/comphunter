"""comphunter —— 元器件检索与比价 Agent（立创/嘉立创/国际站 免 key 数据源）。

用法：
  python -m comphunter search  "stm32f103c8t6"
  python -m comphunter part    C8734 --qty 1,100,1000
  python -m comphunter compare C8734 --qty 1,100,1000
  python -m comphunter substitute C8734 --qty 1,100 --force-cny   # 替代料 + 比价
  python -m comphunter resolve  STM32F103C8T6 --qty 1,100          # 型号变体解析
  python -m comphunter params  stm32f103 --require "CPU Core=Cortex-M3" "Number of I/O>=30"
  python -m comphunter datasheet C8734 -o datasheets
  python -m comphunter bom     "STM32F103C8T6,100"        # BOM 批量报价
  python -m comphunter bom     "STM32F103C8T6,100" --plan  # BOM 最优采购计划
  python -m comphunter webui                              # 浏览器界面
  python -m comphunter mcp                                # MCP stdio 服务器
  python -m comphunter check
"""

__version__ = "0.1.0"
