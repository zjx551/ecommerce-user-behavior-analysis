"""项目共享配置：观察窗口与目录路径。

分析代码只知道研究设计参数（观察窗口、参考日），不知道任何目标指标数值；
目标数值只能由数据经清洗与指标计算后得到。
"""

from datetime import date, datetime, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
RESULTS_DIR = ROOT / "results"
AUDIT_DIR = ROOT / "audit"
OUTPUTS_DIR = ROOT / "outputs"

# 观察窗口：2025-03-01 至 2025-03-30（含首尾，共 30 天）。
# 新用户首次活跃日被设计在 03-01 至 03-23 之间，从而每个队列都有完整的
# D7 观察期（03-23 + 7 天 = 03-30）；指标代码本身仍按通用规则处理
# “观察期不完整则不进分母”，不依赖这一生成设定。
WINDOW_START = date(2025, 3, 1)
WINDOW_END = date(2025, 3, 30)
WINDOW_END_DT = datetime.combine(WINDOW_END, time(23, 59, 59))
# RFM 的 R（距最近一次购买天数）以观察窗口结束的次日为参考日。
REFERENCE_DATE = date(2025, 3, 31)

EVENT_TYPES = ("browse", "favorite", "cart", "purchase")
EVENT_LABELS = {
    "browse": "浏览",
    "favorite": "收藏",
    "cart": "加购",
    "purchase": "购买",
}
