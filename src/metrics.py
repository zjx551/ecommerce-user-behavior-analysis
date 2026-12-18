"""指标计算：漏斗、留存、RFM 及类目/趋势/商品/活跃分层。

所有函数只吃清洗后的事件与维表，口径定义见 README「指标定义」。
本模块不包含任何目标数值常量；简历中的数字全部由这里算出。
"""

import bisect
from collections import Counter, defaultdict
from datetime import timedelta

from .config import EVENT_LABELS, EVENT_TYPES, REFERENCE_DATE, WINDOW_END, WINDOW_START

# ---------------------------------------------------------------- 漏斗

def compute_funnel(clean):
    """浏览→收藏→加购→购买漏斗（去重用户口径、按时间顺序）。

    用户计入某阶段，当且仅当存在严格递增的时间序列
    t_browse < t_favorite < t_cart < t_purchase 走到该阶段；
    即先取首次浏览，其后首次收藏，其后首次加购，其后首次购买。
    """
    times_by_user_type = defaultdict(lambda: defaultdict(list))
    for e in clean:
        times_by_user_type[e["user_id"]][e["event_type"]].append(e["event_time"])

    stage_users = {stage: set() for stage in EVENT_TYPES}
    user_stage = {}  # uid -> 到达的最深阶段（0=未浏览 … 4=购买）
    for uid, by_type in times_by_user_type.items():
        for stage in EVENT_TYPES:
            by_type[stage].sort()
        reached = 0
        cursor = None
        for i, stage in enumerate(EVENT_TYPES):
            times = by_type[stage]
            if cursor is None:
                hit = times[0] if times else None
            else:
                idx = bisect.bisect_right(times, cursor)
                hit = times[idx] if idx < len(times) else None
            if hit is None:
                break
            stage_users[stage].add(uid)
            reached = i + 1
            cursor = hit
        user_stage[uid] = reached

    rows = []
    prev_count = None
    first_count = len(stage_users[EVENT_TYPES[0]])
    for stage in EVENT_TYPES:
        count = len(stage_users[stage])
        rows.append({
            "stage": stage,
            "stage_label": EVENT_LABELS[stage],
            "users": count,
            "step_conversion_pct": (None if prev_count is None
                                    else count / prev_count * 100),
            "overall_conversion_pct": count / first_count * 100 if first_count else None,
            "dropped_users": (None if prev_count is None
                              else prev_count - count),
        })
        prev_count = count
    return {"rows": rows, "stage_users": stage_users, "user_stage": user_stage}


# ---------------------------------------------------------------- 留存

def compute_retention(clean):
    """队列留存：以用户首次活跃日为队列日；
    Dn 留存 = 在队列日 + n 天有任意事件的用户占比。
    分母只含观察期完整的队列（队列日 + n <= 窗口结束日）。"""
    active_dates = defaultdict(set)
    for e in clean:
        active_dates[e["user_id"]].add(e["event_time"].date())

    cohorts = defaultdict(list)  # cohort_date -> [uid]
    first_date = {}
    for uid, dates in active_dates.items():
        fd = min(dates)
        first_date[uid] = fd
        cohorts[fd].append(uid)

    rows = []
    totals = {1: [0, 0], 7: [0, 0]}  # n -> [retained, denominator]
    for cohort_date in sorted(cohorts):
        uids = cohorts[cohort_date]
        row = {"cohort_date": cohort_date.isoformat(), "cohort_users": len(uids)}
        for n in (1, 7):
            observable = cohort_date + timedelta(days=n) <= WINDOW_END
            if observable:
                retained = sum(
                    1 for uid in uids
                    if cohort_date + timedelta(days=n) in active_dates[uid])
                row[f"d{n}_retained_users"] = retained
                row[f"d{n}_retention_pct"] = retained / len(uids) * 100
                totals[n][0] += retained
                totals[n][1] += len(uids)
            else:
                row[f"d{n}_retained_users"] = None
                row[f"d{n}_retention_pct"] = None
        rows.append(row)

    summary = {}
    for n in (1, 7):
        retained, denominator = totals[n]
        summary[f"d{n}"] = {
            "retained_users": retained,
            "denominator_users": denominator,
            "retention_pct": retained / denominator * 100 if denominator else None,
        }
    return {"rows": rows, "summary": summary,
            "active_dates": active_dates, "first_date": first_date}


# ---------------------------------------------------------------- RFM

# 评分阈值（固定分档而非分位数：F 大量并列时分位数分档不稳定，
# 固定阈值可解释、可跨期复用；阈值选取理由见 README）。
def r_score(r_days):
    """R = 参考日距最近一次购买的天数，越小分越高。"""
    if r_days <= 3:
        return 5
    if r_days <= 7:
        return 4
    if r_days <= 14:
        return 3
    if r_days <= 21:
        return 2
    return 1


def f_score(frequency):
    if frequency >= 8:
        return 5
    if frequency >= 6:
        return 4
    if frequency >= 4:
        return 3
    if frequency >= 2:
        return 2
    return 1


def m_score(monetary):
    if monetary >= 5000:
        return 5
    if monetary >= 3000:
        return 4
    if monetary >= 1400:
        return 3
    if monetary >= 600:
        return 2
    return 1


SEGMENT_ORDER = ["重要保持", "重要发展", "重要挽留",
                 "一般保持", "一般发展", "低价值客户"]


def segment_of(r, f, m):
    """按 R/F/M 是否达到“高”档（R>=4、F>=3、M>=3）映射到 6 个客群。

    高低组合共 8 种，合并规则：
      高高高 重要保持 | 高低高 重要发展 | 低·高 重要挽留（久未购但高额）
      高高低 一般保持 | 高低低 一般发展 | 低·低 低价值客户（久未购且低额）
    """
    r_high, f_high, m_high = r >= 4, f >= 3, m >= 3
    if m_high and not r_high:
        return "重要挽留"
    if not m_high and not r_high:
        return "低价值客户"
    if r_high and f_high and m_high:
        return "重要保持"
    if r_high and not f_high and m_high:
        return "重要发展"
    if r_high and f_high and not m_high:
        return "一般保持"
    return "一般发展"  # r_high and not f_high and not m_high


def compute_rfm(clean):
    """对全部付费用户（至少一笔购买）计算 R/F/M、评分与分群。"""
    purchases = defaultdict(list)
    for e in clean:
        if e["event_type"] == "purchase":
            purchases[e["user_id"]].append(e)

    user_rfm = {}
    for uid, events in purchases.items():
        last_date = max(e["event_time"].date() for e in events)
        r_days = (REFERENCE_DATE - last_date).days
        frequency = len(events)
        monetary = sum(e["amount"] for e in events)
        rs, fs, ms = r_score(r_days), f_score(frequency), m_score(monetary)
        user_rfm[uid] = {
            "user_id": uid,
            "r_days": r_days,
            "frequency": frequency,
            "monetary": monetary,
            "r_score": rs, "f_score": fs, "m_score": ms,
            "segment": segment_of(rs, fs, ms),
        }

    paying_users = len(user_rfm)
    total_revenue = sum(v["monetary"] for v in user_rfm.values())
    rows = []
    for segment in SEGMENT_ORDER:
        members = [v for v in user_rfm.values() if v["segment"] == segment]
        n = len(members)
        revenue = sum(v["monetary"] for v in members)
        rows.append({
            "segment": segment,
            "users": n,
            "user_share_pct": n / paying_users * 100 if paying_users else None,
            "avg_r_days": (sum(v["r_days"] for v in members) / n) if n else None,
            "avg_frequency": (sum(v["frequency"] for v in members) / n) if n else None,
            "avg_monetary": (revenue / n) if n else None,  # 人均消费
            "total_revenue": revenue,
            "revenue_share_pct": (revenue / total_revenue * 100
                                  if total_revenue else None),
        })
    return {"rows": rows, "user_rfm": user_rfm,
            "paying_users": paying_users, "total_revenue": total_revenue}


# ------------------------------------------------------- 类目 / 趋势等

def compute_category(clean, products):
    category_of = {p["product_id"]: p["category"] for p in products}
    agg = {}
    for p in products:
        agg.setdefault(p["category"], {
            "category": p["category"], "product_count": 0,
            "browse_events": 0, "favorite_events": 0, "cart_events": 0,
            "purchase_events": 0, "revenue": 0.0,
            "browse_users": set(), "purchase_users": set(),
        })["product_count"] += 1
    for e in clean:
        a = agg[category_of[e["product_id"]]]
        a[f"{e['event_type']}_events"] += 1
        if e["event_type"] == "browse":
            a["browse_users"].add(e["user_id"])
        if e["event_type"] == "purchase":
            a["revenue"] += e["amount"]
            a["purchase_users"].add(e["user_id"])
    rows = []
    for a in agg.values():
        browse_users = len(a["browse_users"])
        purchase_users = len(a["purchase_users"])
        rows.append({
            "category": a["category"],
            "product_count": a["product_count"],
            "browse_events": a["browse_events"],
            "favorite_events": a["favorite_events"],
            "cart_events": a["cart_events"],
            "purchase_events": a["purchase_events"],
            "browse_users": browse_users,
            "purchase_users": purchase_users,
            "purchase_user_conversion_pct": (
                purchase_users / browse_users * 100 if browse_users else None),
            "revenue": a["revenue"],
            "avg_order_value": (a["revenue"] / a["purchase_events"]
                                if a["purchase_events"] else None),
        })
    rows.sort(key=lambda r: r["revenue"], reverse=True)
    return rows


def compute_daily_trend(clean, first_date):
    """窗口内逐日：活跃用户、各类事件、购买用户、收入、新增用户。"""
    days = [WINDOW_START + timedelta(days=i)
            for i in range((WINDOW_END - WINDOW_START).days + 1)]
    new_users = Counter(first_date.values())
    by_day = {d: {"active_users": set(), "purchase_users": set(),
                  "revenue": 0.0, **{f"{t}_events": 0 for t in EVENT_TYPES}}
              for d in days}
    for e in clean:
        d = by_day[e["event_time"].date()]
        d["active_users"].add(e["user_id"])
        d[f"{e['event_type']}_events"] += 1
        if e["event_type"] == "purchase":
            d["purchase_users"].add(e["user_id"])
            d["revenue"] += e["amount"]
    return [{
        "date": d.isoformat(),
        "active_users": len(by_day[d]["active_users"]),
        "new_users": new_users.get(d, 0),
        "browse_events": by_day[d]["browse_events"],
        "favorite_events": by_day[d]["favorite_events"],
        "cart_events": by_day[d]["cart_events"],
        "purchase_events": by_day[d]["purchase_events"],
        "purchase_users": len(by_day[d]["purchase_users"]),
        "revenue": by_day[d]["revenue"],
    } for d in days]


def compute_top_products(clean, products, top_n=20):
    info = {p["product_id"]: p for p in products}
    agg = defaultdict(lambda: {
        "browse_events": 0, "favorite_events": 0, "cart_events": 0,
        "purchase_events": 0, "revenue": 0.0,
        "browse_users": set(), "purchase_users": set(),
    })
    for e in clean:
        a = agg[e["product_id"]]
        a[f"{e['event_type']}_events"] += 1
        if e["event_type"] == "browse":
            a["browse_users"].add(e["user_id"])
        if e["event_type"] == "purchase":
            a["revenue"] += e["amount"]
            a["purchase_users"].add(e["user_id"])
    rows = []
    for pid, a in agg.items():
        browse_users = len(a["browse_users"])
        purchase_users = len(a["purchase_users"])
        rows.append({
            "product_id": pid,
            "category": info[pid]["category"],
            "brand": info[pid]["brand"],
            "base_price": info[pid]["base_price"],
            "browse_events": a["browse_events"],
            "favorite_events": a["favorite_events"],
            "cart_events": a["cart_events"],
            "purchase_events": a["purchase_events"],
            "browse_users": browse_users,
            "purchase_users": purchase_users,
            "purchase_user_conversion_pct": (
                purchase_users / browse_users * 100 if browse_users else None),
            "revenue": a["revenue"],
        })
    rows.sort(key=lambda r: (-r["revenue"], -r["purchase_events"],
                             r["product_id"]))
    ranked = []
    for i, row in enumerate(rows[:top_n], start=1):
        ranked.append({"rank": i, **row})
    return ranked


# 活跃分层：按观察窗口内活跃天数分档，分母为用户维表全部用户
ACTIVITY_TIERS = [
    ("未活跃", 0, 0),
    ("1天", 1, 1),
    ("2-3天", 2, 3),
    ("4-7天", 4, 7),
    ("8-14天", 8, 14),
    ("15天及以上", 15, None),
]


def compute_activity_tiers(clean, users, active_dates):
    purchase_users_by_tier = defaultdict(set)
    revenue_by_tier = Counter()
    events_by_tier = Counter()

    def tier_of(uid):
        days = len(active_dates.get(uid, ()))
        for name, lo, hi in ACTIVITY_TIERS:
            if days >= lo and (hi is None or days <= hi):
                return name
        raise AssertionError(days)

    for e in clean:
        tier = tier_of(e["user_id"])
        events_by_tier[tier] += 1
        if e["event_type"] == "purchase":
            purchase_users_by_tier[tier].add(e["user_id"])
            revenue_by_tier[tier] += e["amount"]

    tier_counts = Counter(tier_of(u["user_id"]) for u in users)
    total_users = len(users)
    rows = []
    for name, _lo, _hi in ACTIVITY_TIERS:
        n = tier_counts.get(name, 0)
        rows.append({
            "tier": name,
            "users": n,
            "user_share_pct": n / total_users * 100 if total_users else None,
            "events": events_by_tier.get(name, 0),
            "purchase_users": len(purchase_users_by_tier.get(name, ())),
            "revenue": revenue_by_tier.get(name, 0.0),
        })
    return rows
