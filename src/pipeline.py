"""流水线编排：生成数据 → 清洗 → 建分析表 → 计算指标 →
写 8 张结果表 + 剔除明细 + HTML 报告。"""

import csv
from pathlib import Path

from . import generate_data, metrics
from .clean_data import REASON_LABELS, REASON_ORDER, build_analysis_tables, load_and_clean
from .config import (AUDIT_DIR, DATA_DIR, OUTPUTS_DIR, RESULTS_DIR,
                     WINDOW_END, WINDOW_START)
from .report import render_report

STAGE_LABELS = {0: "未活跃", 1: "浏览", 2: "收藏", 3: "加购", 4: "购买"}


def _fmt(value, digits=2):
    return "" if value is None else f"{value:.{digits}f}"


def _write_csv(path, fieldnames, rows):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, lineterminator="\n",
                                extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def cleaning_summary_rows(result):
    """01 清洗汇总：原始、四类剔除、合计剔除、保留。"""
    raw = result["raw_count"]
    removed_total = sum(result["reason_counts"].values())
    rows = [{
        "item": "raw", "item_label": "原始事件", "count": raw,
        "share_of_raw_pct": 100.0, "share_of_removed_pct": None,
    }]
    for reason in REASON_ORDER:
        count = result["reason_counts"].get(reason, 0)
        rows.append({
            "item": reason, "item_label": f"剔除-{REASON_LABELS[reason]}",
            "count": count,
            "share_of_raw_pct": count / raw * 100,
            "share_of_removed_pct": (count / removed_total * 100
                                     if removed_total else None),
        })
    rows.append({
        "item": "removed_total", "item_label": "剔除合计", "count": removed_total,
        "share_of_raw_pct": removed_total / raw * 100,
        "share_of_removed_pct": 100.0,
    })
    rows.append({
        "item": "clean", "item_label": "清洗后保留", "count": len(result["clean"]),
        "share_of_raw_pct": len(result["clean"]) / raw * 100,
        "share_of_removed_pct": None,
    })
    return rows


def run_pipeline(regenerate=True, data_dir=DATA_DIR, results_dir=RESULTS_DIR,
                 audit_dir=AUDIT_DIR, outputs_dir=OUTPUTS_DIR):
    """执行完整流水线，返回指标摘要 dict（供 run_all 打印与测试断言）。"""
    if regenerate:
        generate_data.generate(Path(data_dir))

    result = load_and_clean(data_dir)
    clean, users, products = result["clean"], result["users"], result["products"]

    funnel = metrics.compute_funnel(clean)
    retention = metrics.compute_retention(clean)
    rfm = metrics.compute_rfm(clean)
    category_rows = metrics.compute_category(clean, products)
    daily_rows = metrics.compute_daily_trend(clean, retention["first_date"])
    top_product_rows = metrics.compute_top_products(clean, products)
    tier_rows = metrics.compute_activity_tiers(
        clean, users, retention["active_dates"])
    cleaning_rows = cleaning_summary_rows(result)

    results_dir, audit_dir, outputs_dir = (Path(results_dir), Path(audit_dir),
                                           Path(outputs_dir))

    # --- 8 张结果表 -------------------------------------------------------
    _write_csv(results_dir / "01_cleaning_summary.csv",
               ["item", "item_label", "count", "share_of_raw_pct",
                "share_of_removed_pct"],
               [{**r, "share_of_raw_pct": _fmt(r["share_of_raw_pct"]),
                 "share_of_removed_pct": _fmt(r["share_of_removed_pct"])}
                for r in cleaning_rows])

    _write_csv(results_dir / "02_funnel.csv",
               ["stage", "stage_label", "users", "step_conversion_pct",
                "overall_conversion_pct", "dropped_users"],
               [{**r,
                 "step_conversion_pct": _fmt(r["step_conversion_pct"]),
                 "overall_conversion_pct": _fmt(r["overall_conversion_pct"]),
                 "dropped_users": "" if r["dropped_users"] is None
                 else r["dropped_users"]}
                for r in funnel["rows"]])

    _write_csv(results_dir / "03_retention_by_cohort.csv",
               ["cohort_date", "cohort_users", "d1_retained_users",
                "d1_retention_pct", "d7_retained_users", "d7_retention_pct"],
               [{**r,
                 "d1_retained_users": "" if r["d1_retained_users"] is None
                 else r["d1_retained_users"],
                 "d1_retention_pct": _fmt(r["d1_retention_pct"]),
                 "d7_retained_users": "" if r["d7_retained_users"] is None
                 else r["d7_retained_users"],
                 "d7_retention_pct": _fmt(r["d7_retention_pct"])}
                for r in retention["rows"]])

    _write_csv(results_dir / "04_rfm_segments.csv",
               ["segment", "users", "user_share_pct", "avg_r_days",
                "avg_frequency", "avg_monetary", "total_revenue",
                "revenue_share_pct"],
               [{**r, "user_share_pct": _fmt(r["user_share_pct"]),
                 "avg_r_days": _fmt(r["avg_r_days"]),
                 "avg_frequency": _fmt(r["avg_frequency"]),
                 "avg_monetary": _fmt(r["avg_monetary"]),
                 "total_revenue": _fmt(r["total_revenue"]),
                 "revenue_share_pct": _fmt(r["revenue_share_pct"])}
                for r in rfm["rows"]])

    _write_csv(results_dir / "05_category_performance.csv",
               ["category", "product_count", "browse_events",
                "favorite_events", "cart_events", "purchase_events",
                "browse_users", "purchase_users",
                "purchase_user_conversion_pct", "revenue",
                "avg_order_value"],
               [{**r,
                 "purchase_user_conversion_pct":
                     _fmt(r["purchase_user_conversion_pct"]),
                 "revenue": _fmt(r["revenue"]),
                 "avg_order_value": _fmt(r["avg_order_value"])}
                for r in category_rows])

    _write_csv(results_dir / "06_daily_trend.csv",
               ["date", "active_users", "new_users", "browse_events",
                "favorite_events", "cart_events", "purchase_events",
                "purchase_users", "revenue"],
               [{**r, "revenue": _fmt(r["revenue"])} for r in daily_rows])

    _write_csv(results_dir / "07_top_products.csv",
               ["rank", "product_id", "category", "brand", "base_price",
                "browse_events", "favorite_events", "cart_events",
                "purchase_events", "browse_users", "purchase_users",
                "purchase_user_conversion_pct", "revenue"],
               [{**r, "base_price": _fmt(r["base_price"]),
                 "purchase_user_conversion_pct":
                     _fmt(r["purchase_user_conversion_pct"]),
                 "revenue": _fmt(r["revenue"])}
                for r in top_product_rows])

    _write_csv(results_dir / "08_user_activity_tiers.csv",
               ["tier", "users", "user_share_pct", "events",
                "purchase_users", "revenue"],
               [{**r, "user_share_pct": _fmt(r["user_share_pct"]),
                 "revenue": _fmt(r["revenue"])} for r in tier_rows])

    # --- 剔除明细（逐条原因，提交到仓库便于审计） -------------------------
    _write_csv(audit_dir / "removed_rows.csv",
               ["event_id", "user_id", "product_id", "event_type",
                "event_time", "amount", "reason_code", "reason_label"],
               result["removed"])

    # --- 三张分析表（outputs/，不提交） ----------------------------------
    tables = build_analysis_tables(clean, users, products)
    user_rows = []
    for row in tables["user_rows"]:
        uid = row["user_id"]
        stage = funnel["user_stage"].get(uid, 0)
        rfm_info = rfm["user_rfm"].get(uid)
        user_rows.append({
            **row,
            "funnel_stage_reached": STAGE_LABELS[stage],
            "rfm_segment": rfm_info["segment"] if rfm_info else "",
            "r_days": rfm_info["r_days"] if rfm_info else "",
            "r_score": rfm_info["r_score"] if rfm_info else "",
            "f_score": rfm_info["f_score"] if rfm_info else "",
            "m_score": rfm_info["m_score"] if rfm_info else "",
        })
    _write_csv(outputs_dir / "analysis_users.csv",
               ["user_id", "gender", "age_group", "city_tier",
                "registration_date", "channel", "is_active",
                "first_active_date", "last_active_date", "active_days",
                "event_count", "browse_count", "favorite_count",
                "cart_count", "purchase_count", "total_spend",
                "last_purchase_date", "funnel_stage_reached", "rfm_segment",
                "r_days", "r_score", "f_score", "m_score"], user_rows)
    _write_csv(outputs_dir / "analysis_products.csv",
               ["product_id", "category", "brand", "base_price",
                "event_count", "browse_count", "favorite_count",
                "cart_count", "purchase_count", "browse_users",
                "purchase_users", "revenue"], tables["product_rows"])
    _write_csv(outputs_dir / "analysis_behavior.csv",
               ["event_id", "user_id", "product_id", "category",
                "event_type", "event_time", "event_date", "amount"],
               tables["behavior_rows"])

    # --- HTML 报告 ---------------------------------------------------------
    summary = {
        "window_start": WINDOW_START.isoformat(),
        "window_end": WINDOW_END.isoformat(),
        "raw_count": result["raw_count"],
        "removed_count": len(result["removed"]),
        "reason_counts": dict(result["reason_counts"]),
        "clean_count": len(clean),
        "cleaning_rows": cleaning_rows,
        "funnel_rows": funnel["rows"],
        "retention_rows": retention["rows"],
        "retention_summary": retention["summary"],
        "rfm_rows": rfm["rows"],
        "paying_users": rfm["paying_users"],
        "total_revenue": rfm["total_revenue"],
        "category_rows": category_rows,
    }
    results_dir.mkdir(parents=True, exist_ok=True)
    (results_dir / "report.html").write_text(
        render_report(summary), encoding="utf-8")
    return summary
