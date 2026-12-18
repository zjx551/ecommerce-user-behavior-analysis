#!/usr/bin/env python3
"""一条命令复现全部结果：

    python run_all.py                # 重新生成数据并跑完整流水线
    python run_all.py --skip-generate  # 使用 data/ 下已有数据跑流水线

仅使用 Python 3.12 标准库。输出：results/ 下 8 张结果表与 report.html，
audit/removed_rows.csv 剔除明细，outputs/ 下三张分析表。
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from src.clean_data import REASON_LABELS, REASON_ORDER
from src.pipeline import run_pipeline


def main():
    parser = argparse.ArgumentParser(description="电商用户行为分析流水线")
    parser.add_argument("--skip-generate", action="store_true",
                        help="不重新生成模拟数据，直接使用 data/ 下已有文件")
    args = parser.parse_args()

    m = run_pipeline(regenerate=not args.skip_generate)

    print("=== 数据清洗 ===")
    print(f"原始事件 {m['raw_count']:,} 条，剔除脏数据 "
          f"{m['removed_count']:,} 条，清洗后保留 {m['clean_count']:,} 条")
    for reason in REASON_ORDER:
        print(f"  {REASON_LABELS[reason]}："
              f"{m['reason_counts'].get(reason, 0):,} 条")

    print("=== 转化漏斗（去重用户）===")
    for row in m["funnel_rows"]:
        step = ("—" if row["step_conversion_pct"] is None
                else f"{row['step_conversion_pct']:.1f}%")
        print(f"  {row['stage_label']}：{row['users']:,} 人，步间转化 {step}")

    print("=== 队列留存 ===")
    for key, label in (("d1", "D1"), ("d7", "D7")):
        s = m["retention_summary"][key]
        print(f"  {label} 留存 {s['retention_pct']:.1f}%"
              f"（{s['retained_users']:,} / {s['denominator_users']:,}）")

    print(f"=== RFM 分群（付费用户 {m['paying_users']:,} 人，"
          f"总收入 ¥{m['total_revenue']:,.2f}）===")
    for row in m["rfm_rows"]:
        print(f"  {row['segment']}：{row['users']} 人"
              f"（{row['user_share_pct']:.1f}%），"
              f"平均 R {row['avg_r_days']:.1f} 天，"
              f"平均 F {row['avg_frequency']:.1f} 次，"
              f"人均消费 ¥{row['avg_monetary']:,.2f}")

    print("已写出：results/ 8 张结果表 + report.html，"
          "audit/removed_rows.csv，outputs/ 三张分析表")


if __name__ == "__main__":
    main()
