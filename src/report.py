"""HTML 报告生成：自包含单文件，内联 CSS + 内联 SVG 图表，
无外部资源、无 JavaScript。所有数字均由 pipeline 传入的计算结果注入。"""

import html

CSS = """
body { font-family: "PingFang SC", "Microsoft YaHei", sans-serif;
       margin: 0; background: #f5f6f8; color: #1f2430; }
.wrap { max-width: 960px; margin: 0 auto; padding: 32px 20px 56px; }
h1 { font-size: 26px; margin: 0 0 6px; }
h2 { font-size: 19px; margin: 36px 0 12px; border-left: 4px solid #3b6fe0;
     padding-left: 10px; }
.sub { color: #6b7280; font-size: 13px; margin-bottom: 20px; }
.kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
        gap: 12px; }
.kpi { background: #fff; border-radius: 10px; padding: 14px 16px;
       box-shadow: 0 1px 3px rgba(0,0,0,.06); }
.kpi .label { font-size: 12px; color: #6b7280; }
.kpi .value { font-size: 24px; font-weight: 700; margin-top: 4px; }
.kpi .note { font-size: 12px; color: #6b7280; margin-top: 2px; }
.card { background: #fff; border-radius: 10px; padding: 18px 20px;
        box-shadow: 0 1px 3px rgba(0,0,0,.06); margin-bottom: 16px; }
table { border-collapse: collapse; width: 100%; font-size: 13px; }
th, td { padding: 7px 10px; border-bottom: 1px solid #e5e7eb;
         text-align: right; }
th:first-child, td:first-child { text-align: left; }
th { color: #6b7280; font-weight: 600; }
tr.highlight td { background: #fff7e6; font-weight: 600; }
ul { line-height: 1.75; font-size: 14px; padding-left: 20px; }
p { line-height: 1.75; font-size: 14px; }
.foot { color: #9ca3af; font-size: 12px; margin-top: 40px; line-height: 1.7; }
svg text { font-size: 12px; fill: #374151; }
"""


def _pct(value, digits=1):
    return "—" if value is None else f"{value:.{digits}f}%"


def _num(value):
    return f"{value:,}"


def _money(value):
    return f"¥{value:,.0f}"


def bar_chart(items, width=880, bar_height=26, gap=12, color="#3b6fe0",
              label_width=110, value_width=130):
    """水平条形图。items: [(标签, 数值, 数值显示文本)]。"""
    if not items:
        return ""
    max_value = max(v for _, v, _ in items) or 1
    plot_width = width - label_width - value_width
    height = len(items) * (bar_height + gap) + gap
    parts = [f'<svg width="{width}" height="{height}" '
             f'viewBox="0 0 {width} {height}" role="img">']
    for i, (label, value, display) in enumerate(items):
        y = gap + i * (bar_height + gap)
        w = max(2, plot_width * value / max_value)
        parts.append(
            f'<text x="{label_width - 8}" y="{y + bar_height / 2 + 4}" '
            f'text-anchor="end">{html.escape(label)}</text>'
            f'<rect x="{label_width}" y="{y}" width="{w:.1f}" '
            f'height="{bar_height}" rx="4" fill="{color}"/>'
            f'<text x="{label_width + w + 8}" y="{y + bar_height / 2 + 4}">'
            f'{html.escape(display)}</text>')
    parts.append("</svg>")
    return "".join(parts)


def line_chart(series, width=880, height=300):
    """折线图。series: [(名称, 颜色, [(x标签, y值或None), ...])]，
    y 轴为百分比。"""
    pad_left, pad_right, pad_top, pad_bottom = 48, 16, 18, 34
    plot_w = width - pad_left - pad_right
    plot_h = height - pad_top - pad_bottom
    all_values = [v for _, _, pts in series for _, v in pts if v is not None]
    if not all_values:
        return ""
    y_max = max(all_values) * 1.15
    n = max(len(pts) for _, _, pts in series)

    def x_at(i):
        return pad_left + (plot_w * i / (n - 1) if n > 1 else plot_w / 2)

    def y_at(v):
        return pad_top + plot_h * (1 - v / y_max)

    parts = [f'<svg width="{width}" height="{height}" '
             f'viewBox="0 0 {width} {height}" role="img">']
    # 网格线与 y 轴刻度（0 / 中点 / 上限附近取整）
    for frac in (0, 0.5, 1.0):
        v = y_max * frac
        y = y_at(v)
        parts.append(
            f'<line x1="{pad_left}" y1="{y:.1f}" x2="{width - pad_right}" '
            f'y2="{y:.1f}" stroke="#e5e7eb"/>'
            f'<text x="{pad_left - 6}" y="{y + 4:.1f}" text-anchor="end">'
            f'{v:.0f}%</text>')
    # x 轴标签：每隔若干个显示日期（MM-DD）
    labels = series[0][2]
    step = max(1, n // 8)
    for i, (label, _) in enumerate(labels):
        if i % step == 0 or i == n - 1:
            parts.append(
                f'<text x="{x_at(i):.1f}" y="{height - 10}" '
                f'text-anchor="middle">{html.escape(label[5:])}</text>')
    for name, color, pts in series:
        points = " ".join(f"{x_at(i):.1f},{y_at(v):.1f}"
                          for i, (_, v) in enumerate(pts) if v is not None)
        parts.append(f'<polyline points="{points}" fill="none" '
                     f'stroke="{color}" stroke-width="2"/>')
        for i, (_, v) in enumerate(pts):
            if v is not None:
                parts.append(f'<circle cx="{x_at(i):.1f}" cy="{y_at(v):.1f}" '
                             f'r="2.5" fill="{color}"/>')
    # 图例
    lx = pad_left
    for name, color, _ in series:
        parts.append(f'<rect x="{lx}" y="2" width="14" height="4" '
                     f'fill="{color}"/><text x="{lx + 18}" y="8">'
                     f'{html.escape(name)}</text>')
        lx += 18 + len(name) * 13 + 26
    parts.append("</svg>")
    return "".join(parts)


def render_report(m):
    """m 为 pipeline 组装的指标字典，全部为计算结果。"""
    funnel = m["funnel_rows"]
    retention = m["retention_summary"]
    rfm_rows = m["rfm_rows"]
    category_rows = m["category_rows"]

    browse_users = funnel[0]["users"]
    fav_step = funnel[1]  # 浏览→收藏
    # 最大流失环节：步间转化率最低的一步
    steps = [(funnel[i - 1]["stage_label"], funnel[i]["stage_label"],
              funnel[i]["step_conversion_pct"], funnel[i]["dropped_users"])
             for i in range(1, len(funnel))]
    worst_step = min(steps, key=lambda s: s[2])
    low_value = next(r for r in rfm_rows if r["segment"] == "低价值客户")
    keep = next(r for r in rfm_rows if r["segment"] == "重要保持")
    winback = next(r for r in rfm_rows if r["segment"] == "重要挽留")
    top_category = category_rows[0]

    kpi_cards = [
        ("原始事件", _num(m["raw_count"]), "条（含脏数据）"),
        ("剔除脏数据", _num(m["removed_count"]),
         f"占原始 {_pct(m['removed_count'] / m['raw_count'] * 100)}，逐条记录原因"),
        ("清洗后事件", _num(m["clean_count"]), "条"),
        ("活跃用户", _num(browse_users), "人（窗口内有浏览）"),
        ("浏览→收藏转化", _pct(fav_step["step_conversion_pct"]),
         "漏斗最大流失环节" if worst_step[0] == "浏览" else ""),
        ("D1 留存", _pct(retention["d1"]["retention_pct"]),
         f"{_num(retention['d1']['retained_users'])} / "
         f"{_num(retention['d1']['denominator_users'])} 人"),
        ("D7 留存", _pct(retention["d7"]["retention_pct"]),
         f"{_num(retention['d7']['retained_users'])} / "
         f"{_num(retention['d7']['denominator_users'])} 人"),
        ("付费用户", _num(m["paying_users"]),
         f"人，总收入 {_money(m['total_revenue'])}"),
    ]
    kpi_html = "".join(
        f'<div class="kpi"><div class="label">{label}</div>'
        f'<div class="value">{value}</div>'
        f'<div class="note">{note}</div></div>'
        for label, value, note in kpi_cards)

    # 清洗明细表
    cleaning_rows_html = "".join(
        f"<tr><td>{html.escape(r['item_label'])}</td>"
        f"<td>{_num(r['count'])}</td>"
        f"<td>{_pct(r['share_of_raw_pct'], 2)}</td>"
        f"<td>{_pct(r['share_of_removed_pct'], 1) if r['share_of_removed_pct'] is not None else '—'}</td></tr>"
        for r in m["cleaning_rows"] if r["item"] not in ("raw", "clean"))

    # 漏斗表 + 图
    funnel_rows_html = "".join(
        f"<tr><td>{r['stage_label']}</td><td>{_num(r['users'])}</td>"
        f"<td>{_pct(r['step_conversion_pct'])}</td>"
        f"<td>{_pct(r['overall_conversion_pct'])}</td>"
        f"<td>{_num(r['dropped_users']) if r['dropped_users'] is not None else '—'}</td></tr>"
        for r in funnel)
    funnel_chart = bar_chart([
        (r["stage_label"], r["users"],
         f"{_num(r['users'])} 人"
         + (f"（步间 {_pct(r['step_conversion_pct'])}）"
            if r["step_conversion_pct"] is not None else ""))
        for r in funnel])

    # 留存折线（按队列日）
    cohort = m["retention_rows"]
    retention_chart = line_chart([
        ("D1 留存", "#3b6fe0",
         [(r["cohort_date"], r["d1_retention_pct"]) for r in cohort]),
        ("D7 留存", "#e07b3b",
         [(r["cohort_date"], r["d7_retention_pct"]) for r in cohort]),
    ])

    # RFM 表 + 双图（人数 / 人均消费）
    rfm_rows_html = "".join(
        f'<tr class="{"highlight" if r["segment"] in ("重要保持", "低价值客户") else ""}">'
        f"<td>{r['segment']}</td><td>{_num(r['users'])}</td>"
        f"<td>{_pct(r['user_share_pct'])}</td>"
        f"<td>{r['avg_r_days']:.1f}</td><td>{r['avg_frequency']:.1f}</td>"
        f"<td>{_money(r['avg_monetary'])}</td>"
        f"<td>{_money(r['total_revenue'])}</td>"
        f"<td>{_pct(r['revenue_share_pct'])}</td></tr>"
        for r in rfm_rows)
    rfm_count_chart = bar_chart([
        (r["segment"], r["users"],
         f"{_num(r['users'])} 人（{_pct(r['user_share_pct'])}）")
        for r in rfm_rows], color="#3b6fe0")
    rfm_spend_chart = bar_chart([
        (r["segment"], r["avg_monetary"] or 0,
         f"人均 {_money(r['avg_monetary'] or 0)}")
        for r in rfm_rows], color="#2e9e6b")

    # 类目收入图 + 表
    category_chart = bar_chart([
        (r["category"], r["revenue"],
         f"{_money(r['revenue'])}（{r['purchase_events']} 单）")
        for r in category_rows], color="#7b5cd6")
    category_rows_html = "".join(
        f"<tr><td>{html.escape(r['category'])}</td>"
        f"<td>{_num(r['browse_users'])}</td>"
        f"<td>{_num(r['purchase_users'])}</td>"
        f"<td>{_pct(r['purchase_user_conversion_pct'], 2)}</td>"
        f"<td>{_money(r['avg_order_value'] or 0)}</td>"
        f"<td>{_money(r['revenue'])}</td></tr>"
        for r in category_rows)

    insights = [
        f"漏斗最大流失在「{worst_step[0]}→{worst_step[1]}」："
        f"步间转化仅 {_pct(worst_step[2])}，"
        f"流失 {_num(worst_step[3])} 人；其余各步转化均高于此步，"
        f"说明用户的主要犹豫点在“看过之后是否愿意收藏”，"
        f"而非加购或支付环节。",
        f"D1 留存 {_pct(retention['d1']['retention_pct'])}、"
        f"D7 留存 {_pct(retention['d7']['retention_pct'])}："
        f"首次活跃后一周仍回访的用户不足七分之一，"
        f"新用户首日体验与次日触达是留存的主要杠杆。",
        f"付费用户 {_num(m['paying_users'])} 人分为 6 群，"
        f"「低价值客户」{_num(low_value['users'])} 人、"
        f"占 {_pct(low_value['user_share_pct'])}，人均消费仅 "
        f"{_money(low_value['avg_monetary'])} 且平均 "
        f"{low_value['avg_r_days']:.0f} 天未购买，"
        f"对收入贡献 {_pct(low_value['revenue_share_pct'])}；"
        f"「重要保持」仅 {_num(keep['users'])} 人，"
        f"人均消费 {_money(keep['avg_monetary'])} 为各群最高，"
        f"贡献收入 {_pct(keep['revenue_share_pct'])}。",
        f"类目收入以「{html.escape(top_category['category'])}」最高"
        f"（{_money(top_category['revenue'])}，"
        f"客单价 {_money(top_category['avg_order_value'] or 0)}），"
        f"高客单类目是收入主力，低客单类目则承接了大部分低频购买。",
    ]
    insights_html = "".join(f"<li>{text}</li>" for text in insights)

    recommendations = [
        f"<b>先防流失、再谈召回。</b>「重要保持」平均距最近购买仅 "
        f"{keep['avg_r_days']:.1f} 天、平均购买 {keep['avg_frequency']:.1f} 次、"
        f"人均消费 {_money(keep['avg_monetary'])}，当前仍活跃；"
        f"对该群做“召回”的正确时点是 R 刚开始变大时——建议设 R≥7 天"
        f"（跌出 R 高档）为预警线，触发专属触达，而不是等流失后再大额补贴。",
        "<b>权益型召回而非降价型。</b>该群对价格不敏感、对确定性敏感："
        "优先给新品优先购、专属客服、免邮/延保等权益，"
        "避免无差别优惠券侵蚀其本来就会发生的复购（补贴浪费）。",
        "<b>按购买节奏做补货/上新提醒。</b>用其历史购买间隔与偏好类目"
        "做个性化提醒（常购类目上新、配件/耗材补货），"
        "触达频次设上限并保留退订，避免打扰高价值用户。",
        "<b>小流量 A/B 验证。</b>召回动作先在该群内随机分流，"
        "以 14 天复购率与人均收入为指标，确认增量后再扩量；"
        "同时监控触达后的卸载/退订率作为护栏指标。",
        f"<b>次优先「重要挽留」。</b>该群 {_num(winback['users'])} 人、"
        f"人均消费 {_money(winback['avg_monetary'])} 但平均 "
        f"{winback['avg_r_days']:.0f} 天未购买，是真正的“已流失高价值”人群，"
        "可用限时权益做一轮定向召回，成本上限按其历史人均消费的一定比例设定；"
        f"「低价值客户」占 {_pct(low_value['user_share_pct'])}，"
        "只做低成本自动化触达，不投入人工与大额补贴。",
        f"<b>漏斗侧配合。</b>「浏览→收藏」转化仅 "
        f"{_pct(fav_step['step_conversion_pct'])}，"
        "在商品详情页强化收藏理由（降价提醒、库存提醒、收藏夹专属价），"
        "把更多浏览用户沉淀为可触达的收藏用户，为后续召回储备人群。",
    ]
    recommendations_html = "".join(f"<li>{text}</li>" for text in recommendations)

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>电商用户行为分析报告</title>
<style>{CSS}</style>
</head>
<body>
<div class="wrap">
<h1>电商用户行为分析报告</h1>
<div class="sub">观察窗口 {m['window_start']} 至 {m['window_end']} ·
数据为固定种子模拟生成（见 README）· 全部指标由脚本计算，零第三方依赖</div>

<div class="kpis">{kpi_html}</div>

<h2>数据清洗</h2>
<div class="card">
<p>原始事件 {_num(m['raw_count'])} 条，按空值/无效值 → 未来时间 →
维表失联 → 重复的优先级逐条判定，共剔除 {_num(m['removed_count'])} 条
（明细见 audit/removed_rows.csv，逐条标注原因），
保留 {_num(m['clean_count'])} 条进入分析。</p>
<table>
<tr><th>剔除原因</th><th>条数</th><th>占原始</th><th>占剔除</th></tr>
{cleaning_rows_html}
</table>
</div>

<h2>转化漏斗（去重用户 · 按时间顺序）</h2>
<div class="card">
{funnel_chart}
<table>
<tr><th>阶段</th><th>用户数</th><th>步间转化</th><th>整体转化</th><th>流失用户</th></tr>
{funnel_rows_html}
</table>
</div>

<h2>队列留存</h2>
<div class="card">
<p>以首次活跃日为队列日；D1 留存 {_pct(retention['d1']['retention_pct'])}
（{_num(retention['d1']['retained_users'])} / {_num(retention['d1']['denominator_users'])}），
D7 留存 {_pct(retention['d7']['retention_pct'])}
（{_num(retention['d7']['retained_users'])} / {_num(retention['d7']['denominator_users'])}）。
分母只含观察期完整的队列。</p>
{retention_chart}
</div>

<h2>RFM 分群（付费用户 {_num(m['paying_users'])} 人）</h2>
<div class="card">
<p>人数分布：</p>
{rfm_count_chart}
<p>人均消费（平均 M）：</p>
{rfm_spend_chart}
<table>
<tr><th>客群</th><th>人数</th><th>占比</th><th>平均 R(天)</th>
<th>平均 F(次)</th><th>人均消费</th><th>总收入</th><th>收入占比</th></tr>
{rfm_rows_html}
</table>
</div>

<h2>类目表现</h2>
<div class="card">
{category_chart}
<table>
<tr><th>类目</th><th>浏览用户</th><th>购买用户</th><th>购买转化</th>
<th>客单价</th><th>收入</th></tr>
{category_rows_html}
</table>
</div>

<h2>关键洞察</h2>
<div class="card"><ul>{insights_html}</ul></div>

<h2>召回建议（围绕「重要保持」客群）</h2>
<div class="card"><ul>{recommendations_html}</ul></div>

<div class="foot">
口径说明：漏斗为去重用户且要求阶段时间严格递增；留存以首次活跃日为队列日、
分母只含观察期完整队列；RFM 参考日为窗口结束次日，评分采用固定阈值分档，
分群规则见 README。本报告数据为模拟数据，植入结构与局限性见 README，
结论不可直接外推到真实业务。
</div>
</div>
</body>
</html>
"""
